"""Video preparation reuse without a GPU or an H3 checkpoint."""
import copy
from pathlib import Path
import subprocess
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import torch
from safetensors.torch import save_file

from sam3d_funscript.foley import DEFAULTS, settings
from sam3d_funscript.foley_media import (
    describe, generate, proxy, probe, video_cache_path, read_video_cache, write_video_cache,
)


class VideoCacheTests(unittest.TestCase):
    def setUp(self):
        handoff = patch('sam3d_funscript.vllm_client.offload_for_generation')
        handoff.start(); self.addCleanup(handoff.stop)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/'source.mp4'; self.vae = self.root/'video-vae.safetensors'
        self.source.write_bytes(b'video'); self.vae.write_bytes(b'vae')
        self.working = self.root/'working.mp4'; self.working.write_bytes(b'working')
        self.cache = self.root/'cache'

    def test_sizes_are_independent_and_legacy_h3_choice_is_preserved(self):
        for size in (.3, .5, .75, 1, 1.5, 2, 0, 3.2):
            options = settings({'megapixels': size})
            self.assertEqual(options['megapixels'], size)
            self.assertEqual(options['preview_megapixels'], .3)
        for key in ('megapixels', 'preview_megapixels'):
            for value in (True, None, -.1, '0.5', float('nan'), float('inf')):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError): settings({key: value})
        class BeforeFrames(Exception): pass
        for options, expected in [({**DEFAULTS, 'megapixels': 2, 'preview_megapixels': .3}, .3),
                                  ({k: v for k, v in {**DEFAULTS, 'megapixels': .5}.items() if k != 'preview_megapixels'}, .5)]:
            with patch('sam3d_funscript.foley_media.proxy', side_effect=BeforeFrames) as make:
                with self.assertRaises(BeforeFrames): describe(self.source, self.cache, {'settings': options}, lambda: None, lambda _: None)
                self.assertEqual(make.call_args.args[2], expected)

    def key(self, start=0, end=1, padded=39):
        return video_cache_path(self.source, self.working, self.cache, self.vae, start, end, padded)

    def test_key_tracks_files_and_segment_boundaries(self):
        before = self.key()
        self.assertNotEqual(before, self.key(start=.1))
        self.assertNotEqual(before, self.key(end=1.1))
        self.assertNotEqual(before, self.key(padded=56))
        for path in (self.source, self.working, self.vae):
            before = self.key(); path.write_bytes(path.read_bytes()+b'changed')
            self.assertNotEqual(before, self.key(), path.name)

    def test_cache_round_trip_corruption_and_cancellation(self):
        path = self.key()
        visual = torch.linspace(-2, 2, 24*12*6*8).reshape(1,24,12,6,8).to(torch.bfloat16)
        frame = torch.randint(0, 256, (1,96,128,3), dtype=torch.uint8).float()/255
        write_video_cache(path, visual, frame, 39, lambda: None)
        cached, first = read_video_cache(path, 39)
        self.assertTrue(torch.equal(cached, visual)); self.assertEqual(cached.dtype, visual.dtype)
        self.assertTrue(torch.equal(first, frame))
        self.assertIsNone(read_video_cache(path, 56))
        path.write_bytes(b'interrupted write')
        self.assertIsNone(read_video_cache(path, 39))
        bad = visual.clone(); bad[0,0,0,0,0] = float('nan')
        save_file({'visual': bad, 'frame': (frame*255).to(torch.uint8)}, str(path), metadata={'frames':'39'})
        self.assertIsNone(read_video_cache(path, 39))
        path.unlink()
        with self.assertRaises(InterruptedError):
            write_video_cache(path, visual, frame, 39, MagicMock(side_effect=[None, InterruptedError('Stop')]))
        self.assertFalse(path.exists()); self.assertEqual(list(path.parent.iterdir()), [])

    def test_unwritable_cache_does_not_fail_generation(self):
        with patch('safetensors.torch.save_file', side_effect=OSError('Disk full')):
            write_video_cache(self.key(), torch.zeros(1,24,12,6,8), torch.zeros(1,96,128,3), 39, lambda: None)
        self.assertEqual(list(self.key().parent.iterdir()), [])

    def test_source_size_keeps_dimensions_and_higher_budgets_do_not_upscale(self):
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=640x384:rate=24',
                        '-t','0.25','-c:v','libx264','-threads','1',str(self.source)], check=True)
        sizes = []
        for size in (.1, 1, 0):
            path, _ = proxy(self.source, self.cache, size, lambda: None, lambda _: None)
            info = probe(path, lambda: None); sizes.append((info['width'], info['height']))
        self.assertLess(sizes[0][0], 640)
        self.assertEqual(sizes[1:], [(640,384), (640,384)])

    def test_second_take_skips_decode_and_video_vae_but_reconditions_prompt(self):
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=128x96:rate=24',
                        '-t','1','-c:v','libx264','-threads','1',str(self.source)], check=True)
        class Nested:
            def __init__(self, tensors): self.tensors = tensors
            def unbind(self): return self.tensors
        model = types.SimpleNamespace(model=types.SimpleNamespace(model_config=types.SimpleNamespace(unet_config={'image_model':'minimax_h3'})))
        nodes = MagicMock(); nodes.UNETLoader.return_value.load_unet.return_value = (model,)
        encoder = nodes.CLIPLoader.return_value.load_clip.return_value[0]
        video_vae = MagicMock(); video_vae.encode.return_value = torch.linspace(-2,2,24*12*6*8).reshape(1,24,12,6,8)
        nodes.VAELoader.return_value.load_vae.side_effect = lambda name: (video_vae if name == DEFAULTS['video_vae'] else object(),)
        nodes.LoraLoaderModelOnly.return_value.load_lora_model_only.return_value = (model,)
        sampler = nodes.NODE_CLASS_MAPPINGS['MiniMaxH3ChainAudioRefineSampler'].return_value
        seen = []
        def sample(*args):
            seen.append(args[3]['samples'].unbind()[0].clone()); return ({},)
        sampler.refine.side_effect = sample
        def empty(width, height, padded): return {'samples': Nested((torch.empty(0), torch.zeros(1,32,2,1)))}, padded
        modules = {'nodes': nodes, 'folder_paths': types.SimpleNamespace(get_full_path_or_raise=lambda *_: str(self.vae)),
                   'comfy.nested_tensor': types.SimpleNamespace(NestedTensor=Nested),
                   'comfy_extras.nodes_minimax_h3': types.SimpleNamespace(MiniMaxH3SigmaShift=MagicMock(), _empty_av_latent=empty),
                   'comfy_extras.nodes_audio': types.SimpleNamespace(vae_decode_audio=lambda *_: {'sample_rate':32000,'waveform':torch.zeros(1,2,64000)})}
        first = self.root/'first'; second = self.root/'second'; first.mkdir(); second.mkdir(); messages = []
        job = {'settings': copy.deepcopy(DEFAULTS), 'prompt':'A clock ticks.'}
        with patch.dict('sys.modules', modules), patch('sam3d_funscript.foley_media.validate_models'):
            generate(self.source, self.cache, first, job, lambda: None, messages.append)
            frame = encoder.tokenize.call_args.kwargs['images'][0].clone()
            video_vae.encode.assert_called_once(); nodes.VAELoader.return_value.load_vae.reset_mock()
            job['prompt'] = 'Rain in a quiet room.'
            job['settings'].update(seed=5, model='another-h3', lora='another-lora', steps=40, preview_megapixels=.5)
            with patch('av.open', side_effect=AssertionError('Cache hit must not decode the working video')):
                generate(self.source, self.cache, second, job, lambda: None, messages.append)
            video_vae.encode.assert_called_once()
            nodes.VAELoader.return_value.load_vae.assert_called_once_with(DEFAULTS['audio_vae'])
            self.assertTrue(encoder.tokenize.call_args.args[0].startswith(job['prompt']))
            self.assertTrue(torch.equal(encoder.tokenize.call_args.kwargs['images'][0], frame))
            self.assertTrue(torch.equal(seen[0], seen[1]))
            self.assertTrue(any('Reusing cached video encoding' in m for m in messages))
            self.assertTrue((second/'audio.flac').is_file())
            # A broken cache is rebuilt rather than stranding a take.
            next((self.cache/'video-latents').glob('*.safetensors')).write_bytes(b'broken')
            third = self.root/'third'; third.mkdir()
            generate(self.source, self.cache, third, job, lambda: None, messages.append)
            self.assertEqual(video_vae.encode.call_count, 2)
            # Voice conditioning reaches every segment of the frozen-video
            # sampler, and the sample is encoded once for the entire take.
            fourth = self.root/'fourth'; fourth.mkdir()
            voice = dict(kind='audio', ref_audio_t=100, audio_latent=torch.ones(1,32,2,100))
            job.update(mode='voice', voice={'name':'Synthetic voice'}, voice_path='/synthetic.mp3')
            encoder.encode_from_tokens_scheduled.return_value = [['text', {}]]
            def set_values(conditioning, values): return [[text, {**meta, **values}] for text, meta in conditioning]
            def sample_voice(*args):
                self.assertIs(args[1][0][1]['minimax_refs'][0], voice)
                self.assertIs(args[1], args[2])
                self.assertIs(args[3], args[4])
                return ({},)
            sampler.refine.reset_mock(); sampler.refine.side_effect = sample_voice
            with patch.dict('sys.modules', {'node_helpers':types.SimpleNamespace(conditioning_set_values=set_values)}), \
                 patch('sam3d_funscript.foley_media.encode_voice_reference', return_value=voice) as encode, \
                 patch('sam3d_funscript.foley_media.segment_windows', return_value=[(0,.75),(.5,1)]):
                generate(self.source, self.cache, fourth, job, lambda: None, messages.append)
            encode.assert_called_once(); self.assertEqual(sampler.refine.call_count, 2)
            self.assertEqual([item['type'] for item in encoder.tokenize.call_args.kwargs['minimax_ref_items']], ['image','audio'])


if __name__ == '__main__': unittest.main()
