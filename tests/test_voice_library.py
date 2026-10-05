import copy
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import torch

from sam3d_funscript.voice_library import VoiceLibrary, REPO, catalog_entries, voice_key
from sam3d_funscript.foley_media import encode_voice_reference, audio_conditioning, conditioning_prompt


class VoiceLibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.library = VoiceLibrary(self.root/'cache', self.root/'config'/'token')
        self.source = self.root/'sample.mp3'; self.source.write_bytes(b'approved sample')
        self.item = dict(model_id='123', name='Synthetic voice', duration_seconds=2.5, decision='keep',
            preview_file='previews/sample.mp3', audio_metrics=dict(file_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest()),
            preview_url='https://external.example/never-download-this', download_url='https://external.example/model.zip')

    def voice(self): return catalog_entries({'voices':[self.item]}, 'a'*40)[0]

    def test_only_approved_audio_and_minimal_metadata_are_kept(self):
        voice = self.voice()
        self.assertEqual(voice['path'], 'curated/previews/sample.mp3')
        self.assertNotIn('external.example', json.dumps(voice))
        self.assertEqual(len(catalog_entries({'voices':[self.item, {**self.item, 'decision':'reject'}, self.item]}, 'a'*40)), 1)
        for invalid in ('../previews/x.mp3', '/previews/x.mp3', 'previews/../x.mp3', 'previews\\x.mp3', 'previews/a.zip', 'https://other/x.mp3'):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                catalog_entries({'voices':[{**self.item, 'preview_file':invalid}]}, 'a'*40)
        with self.assertRaises(ValueError): catalog_entries({'voices':[self.item]}, 'main')

    def test_token_is_private_and_status_never_returns_it(self):
        token = 'hf_SyntheticTestCredential'
        with patch('huggingface_hub.get_token', return_value='hf_ExistingCredential'):
            self.assertEqual(self.library.status()['auth'], 'existing')
            result = self.library.save_token(token)
            self.assertEqual(stat.S_IMODE(self.library.token_path.stat().st_mode), 0o600)
            self.assertEqual(self.library.token(), token)
            self.assertEqual(result['auth'], 'saved'); self.assertNotIn(token, json.dumps(result))
            with self.assertRaises(ValueError): self.library.save_token('bad\n'+token)
            self.assertEqual(self.library.token(), token)
            self.assertEqual(self.library.forget_token()['auth'], 'existing')
            self.assertFalse(self.library.token_path.exists())

    def test_sample_download_is_pinned_verified_and_reused_without_network(self):
        voice = self.voice()
        with patch.object(self.library, '_download', return_value=self.source) as download:
            first = self.library.audio(voice)
            download.assert_called_once_with('curated/previews/sample.mp3', 'a'*40)
            self.assertEqual(first.read_bytes(), self.source.read_bytes())
            self.assertEqual(self.library.audio(voice), first)
            self.assertEqual(download.call_count, 1)
            first.write_bytes(b'corruption')
            self.assertEqual(self.library.audio(voice).read_bytes(), self.source.read_bytes())
            self.assertEqual(download.call_count, 2)
            first.unlink(); self.source.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'checksum'): self.library.audio(voice)
            self.assertFalse(first.exists())
        with self.assertRaises(ValueError): self.library.audio({**voice, 'repo':'another/repo'})

    def test_refresh_is_atomic_and_choices_are_stable(self):
        self.library.save_token('hf_SyntheticCredential')
        catalog = self.root/'catalog.json'; catalog.write_text(json.dumps({'voices':[self.item]}))
        with patch('huggingface_hub.HfApi') as api, patch.object(self.library, '_download', return_value=catalog):
            api.return_value.repo_info.return_value.sha = 'a'*40
            self.assertEqual(self.library.refresh()['count'], 1)
            api.assert_called_with(endpoint='https://huggingface.co', token='hf_SyntheticCredential')
            first = self.library.choose('a'*32)
            self.assertEqual(first, self.library.choose('a'*32))
            first['name'] = 'changed'
            self.assertEqual(self.library.choose('a'*32)['name'], 'Synthetic voice')
            catalog.write_text('{broken')
            with self.assertRaises(ValueError): self.library.refresh()
            self.assertEqual(self.library.status()['count'], 1)
        index = self.library.index(); index['voices'] = [{**self.voice(), 'id':str(i)} for i in range(112)]
        (self.library.root/'index.json').write_text(json.dumps(index))
        self.assertGreater(len({self.library.choose(str(i))['id'] for i in range(50)}), 25)

    def test_network_errors_cannot_echo_credentials(self):
        self.library.save_token('hf_TestSecret')
        with patch('huggingface_hub.hf_hub_download', side_effect=RuntimeError('Authorization: Bearer hf_TestSecret')):
            with self.assertRaises(ValueError) as error: self.library.audio(self.voice())
            self.assertNotIn('hf_TestSecret', str(error.exception))
        with patch('huggingface_hub.HfApi') as api:
            api.return_value.repo_info.side_effect = RuntimeError('hf_TestSecret')
            with self.assertRaises(ValueError) as error: self.library.refresh()
            self.assertNotIn('hf_TestSecret', str(error.exception))

    def test_manual_selection_is_stable_and_never_falls_back_to_random(self):
        first = self.voice(); second = {**first, 'path':'curated/previews/another.mp3'}
        self.library.root.mkdir()
        index = self.library.root/'index.json'
        index.write_text(json.dumps({'voices':[first, second]}))
        with patch('huggingface_hub.get_token', return_value=None):
            choices = self.library.status()['voices']
        self.assertEqual(len({v['key'] for v in choices}), 2, 'Repeated model IDs still have distinct sample choices')
        key = voice_key(second)
        self.assertEqual(self.library.selected(key), second)
        updated = {**second, 'name':'Updated name', 'revision':'b'*40, 'sha256':'c'*64}
        index.write_text(json.dumps({'voices':[updated, first]}))
        self.assertEqual(self.library.selected(key), updated)
        for invalid in ('', '../sample', 'z'*32, '0'*32):
            with self.subTest(key=invalid), self.assertRaises(ValueError): self.library.selected(invalid)
        index.write_text(json.dumps({'voices':[first]}))
        with self.assertRaisesRegex(ValueError, 'unavailable'): self.library.selected(key)

    def test_audio_reference_uses_native_vae_and_reaches_conditioning(self):
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=240:sample_rate=22050',
                        '-t','0.5','-ac','1',str(self.source)], check=True)
        latent = torch.zeros(1,32,2,20)
        encoder = MagicMock(return_value=(latent,20))
        with patch.dict('sys.modules', {'comfy_extras.nodes_minimax_h3':types.SimpleNamespace(_encode_ref_audio=encoder)}):
            block = encode_voice_reference(object(), self.source, lambda: None)
        audio = encoder.call_args.args[1]
        self.assertEqual(audio['sample_rate'], 32000); self.assertEqual(tuple(audio['waveform'].shape), (1,2,16000))
        self.assertTrue(torch.equal(audio['waveform'][0,0], audio['waveform'][0,1]))
        clip = MagicMock(); clip.encode_from_tokens_scheduled.return_value = [['text', {'original':'kept'}]]
        def set_values(conditioning, extra): return [[text, {**metadata, **extra}] for text, metadata in conditioning]
        with patch.dict('sys.modules', {'node_helpers':types.SimpleNamespace(conditioning_set_values=set_values)}):
            result = audio_conditioning(clip, 'Use <Audio 1>.', torch.zeros(1,32,32,3), block)
        refs = clip.tokenize.call_args.kwargs['minimax_ref_items']
        self.assertEqual([item['type'] for item in refs], ['image','audio'])
        self.assertEqual(result[0][1]['original'], 'kept')
        self.assertIs(result[0][1]['minimax_refs'][0]['audio_latent'], latent)
        prompt = conditioning_prompt(dict(mode='inner_voice', prompt='Hello.', voice=self.voice()), 0, 3)
        self.assertIn('<Audio 1>', prompt); self.assertIn('internal monologue', prompt)
        self.assertIn('(S1) uses the voice from <Audio 1>.', prompt)
        self.assertNotIn('Do not repeat the sample words', prompt)


class VoicePreviewRouteTests(unittest.IsolatedAsyncioTestCase):
    setUp = VoiceLibraryTests.setUp
    voice = VoiceLibraryTests.voice

    async def test_preview_serves_only_a_valid_catalogue_sample(self):
        from aiohttp import web
        from sam3d_funscript.foley_routes import register
        handlers = {}
        class Routes:
            def get(self, path):
                def capture(handler): handlers[path] = handler; return handler
                return capture
            def post(self, path): return lambda handler: handler
        server = types.SimpleNamespace(routes=Routes())
        register(server, lambda: types.SimpleNamespace(root=self.root))
        self.library.root.mkdir()
        (self.library.root/'index.json').write_text(json.dumps({'voices':[self.voice()]}))
        store = types.SimpleNamespace(folders=types.SimpleNamespace(entry=MagicMock()), voice_library=lambda:self.library)
        request = types.SimpleNamespace(match_info={'folder':'f'*32, 'clip':'a'*32, 'voice':voice_key(self.voice())})
        handler = handlers['/sam3d_funscript/foley/{folder}/{clip}/voice-preview/{voice}']
        with patch('sam3d_funscript.foley.FoleyStore', return_value=store), patch.object(self.library, '_download', return_value=self.source) as download:
            response = await handler(request)
            self.assertIsInstance(response, web.FileResponse)
            self.assertEqual(response.headers['Cache-Control'], 'private, no-cache')
            self.assertEqual(response._path.read_bytes(), self.source.read_bytes())
            store.folders.entry.assert_called_once_with('f'*32, 'a'*32)
            self.assertEqual(download.call_count, 1)
            request.match_info['voice'] = '../arbitrary-file'
            with self.assertRaises(web.HTTPBadRequest): await handler(request)
            self.assertEqual(download.call_count, 1)
            request.match_info['voice'] = voice_key(self.voice())
            store.folders.entry.side_effect = ValueError('Missing clip')
            with self.assertRaises(web.HTTPBadRequest): await handler(request)
            self.assertEqual(download.call_count, 1)


if __name__ == '__main__': unittest.main()
