import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import types
import unittest
import zipfile
from unittest.mock import patch

from PIL import Image

from sam3d_funscript.folder_store import FolderStore
from sam3d_funscript.processing_store import PlanConflict
from sam3d_funscript.variants import VariantStore, DEFAULTS, ENGINES, settings, signature
from sam3d_funscript.variant_media import capabilities, validate_models, segments, scene_boundaries, frames, proxy, generation_size, fit_geometry, picture
from sam3d_funscript.foley_media import probe


class VariantsTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        library=self.root/'clips';library.mkdir();self.video=library/'neutral.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=128x96:r=30:d=1.1',
                        '-c:v','libx264','-pix_fmt','yuv420p',str(self.video)],check=True)
        self.script=self.video.with_suffix('.funscript')
        self.script.write_text(json.dumps({'version':'1.0','actions':[{'at':0,'pos':20},{'at':1000,'pos':80}]}))
        self.folders=FolderStore(self.root/'output');listing=self.folders.prepare(str(library))
        self.folder=listing['folder'];self.clip=listing['entries'][0]['id'];self.store=VariantStore(self.folders.root)
        self.directory=self.store.directory(self.folder,self.clip)

    def image(self,role='face'):
        data=io.BytesIO();Image.new('RGB',(16,16),'white').save(data,format='PNG')
        return self.store.upload(self.folder,self.clip,role,data.getvalue())

    def setup_generation(self):
        self.image();self.store.save(self.folder,self.clip,{'prompt':'Keep the original movement.'})
        self.store.prepare(self.folder,self.clip,'mask','a'*32)
        def mask(source,directory,job,check,progress):
            key=signature(job['source'],job['settings'],job['assets']);path=directory/'masks'/key;path.mkdir(parents=True)
            (path/'alpha.mkv').write_bytes(b'placeholder')
            return {'key':key}
        self.store.run(self.folder,self.clip,'a'*32,workers={'mask':mask})

    def render_fake(self,ident='b'*32):
        self.store.prepare(self.folder,self.clip,'generate',ident)
        def render(source,directory,job,check,progress):
            target=directory/job['id'];target.mkdir();shutil.copyfile(source,target/'video.mp4')
            return {'duration_ms':1100}
        return self.store.run(self.folder,self.clip,ident,workers={'generate':render})

    def test_variants_share_scripts_and_survive_lost_folder_record(self):
        self.setup_generation();before=self.script.read_bytes();self.render_fake();value=self.render_fake('c'*32)
        self.assertEqual(len(value['takes']),2)
        self.assertEqual(self.script.read_bytes(),before)
        self.assertEqual(list(self.directory.rglob('*.funscript')),[])
        self.assertTrue(all(t['script_owner']==self.clip for t in value['takes']))
        self.folders.path(self.folder).unlink()
        recovered=VariantStore(self.folders.root).read(self.folder,self.clip)
        self.assertEqual([t['id'] for t in recovered['takes']],['b'*32,'c'*32])
        self.assertTrue(all(t['compatible'] for t in recovered['takes']))
        self.store.rename(self.folder,self.clip,'b'*32,'Alternate costume')
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['name'],'Alternate costume')
        self.video.with_suffix('.roll.funscript').write_bytes(before)
        payload,name=self.store.script_bundle(self.folder,self.clip,'b'*32)
        self.assertEqual(name,'neutral-alt-bbbbbbbb-scripts.zip')
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertEqual(archive.namelist(),['neutral-alt-bbbbbbbb.funscript','neutral-alt-bbbbbbbb.roll.funscript'])
            self.assertEqual(archive.read(archive.namelist()[0]),before)

    def test_valid_main_script_is_required(self):
        self.assertTrue(self.store.read(self.folder,self.clip)['eligible'])
        self.script.unlink();self.assertFalse(self.store.read(self.folder,self.clip)['eligible'])
        with self.assertRaisesRegex(ValueError,'Main'):self.store.prepare(self.folder,self.clip,'prompt','a'*32)
        self.script.write_text('{not json');self.assertFalse(self.store.read(self.folder,self.clip)['eligible'])

    def test_manual_seed_and_frame_time_are_saved_together(self):
        self.store.save(self.folder,self.clip,{'settings':{**DEFAULTS,'video_megapixels':2,'model':'custom.safetensors'}})
        data=io.BytesIO();Image.new('L',(128,96),255).save(data,format='PNG')
        result=self.store.upload(self.folder,self.clip,'seed',data.getvalue(),seed_time=.375)
        self.assertEqual(result['settings']['mask_time'],.375)
        self.assertEqual(result['settings']['video_megapixels'],2)
        self.assertEqual(result['settings']['model'],'custom.safetensors')
        job=self.store.prepare(self.folder,self.clip,'mask','f'*32)
        self.assertEqual(job['settings']['mask_time'],.375)
        self.assertEqual(job['assets']['seed'],result['assets']['seed'])
        with self.assertRaises(PlanConflict):self.store.upload(self.folder,self.clip,'seed',data.getvalue(),seed_time=.75)
        self.store.update(self.folder,self.clip,job['id'],state='stopped')
        with self.assertRaises(ValueError):self.store.upload(self.folder,self.clip,'seed',data.getvalue(),seed_time=float('nan'))
        empty=io.BytesIO();Image.new('L',(128,96),0).save(empty,format='PNG')
        with self.assertRaisesRegex(ValueError,'Paint'):self.store.upload(self.folder,self.clip,'seed',empty.getvalue(),seed_time=.75)
        result2=self.store.read(self.folder,self.clip)
        self.assertEqual(result2['settings']['mask_time'],.375)
        self.assertEqual(result2['assets'],result['assets'])

    def test_mask_cache_tracks_inputs_but_not_model_or_prompt(self):
        self.setup_generation();value=self.store.read(self.folder,self.clip);self.assertTrue(value['mask_current'])
        self.image('body');self.assertTrue(self.store.read(self.folder,self.clip)['mask_current'])
        self.store.save(self.folder,self.clip,{'prompt':'Different appearance','settings':{**DEFAULTS,'model':'Eros-beta5.safetensors','engine':'dmad'}})
        self.assertTrue(self.store.read(self.folder,self.clip)['mask_current'])
        self.store.save(self.folder,self.clip,{'settings':{**DEFAULTS,'mask_time':.5}})
        self.assertFalse(self.store.read(self.folder,self.clip)['mask_current'])
        with self.assertRaisesRegex(ValueError,'mask'):self.store.prepare(self.folder,self.clip,'generate','b'*32)

    def test_video_resolution_defaults_and_larger_sizes_are_independent_of_foley(self):
        from sam3d_funscript.foley import settings as foley_settings
        self.assertEqual((settings({})['video_megapixels'],settings({})['size_multiple']),(.5,128))
        # Saved settings from the original Foley-derived UI do not pin new renders to its size.
        self.assertEqual(settings({'megapixels':.3})['video_megapixels'],.5)
        self.assertNotIn('megapixels',settings({}))
        for size in (.3,.5,1,2,4,8,16):
            self.assertEqual(settings({'video_megapixels':size})['video_megapixels'],size)
        self.assertEqual(foley_settings({})['megapixels'],.3)
        self.assertEqual(foley_settings({'megapixels':2})['megapixels'],2)
        self.assertEqual(settings({'megapixels':2})['video_megapixels'],.5)
        for bad in (None,True,0,float('inf'),float('nan'),17):
            with self.assertRaises(ValueError):settings({'video_megapixels':bad})
        for bad in (None,True,0,48,128.5):
            with self.assertRaises(ValueError):settings({'size_multiple':bad})

    def test_bfs_dimensions_crop_and_reference_image_size(self):
        self.assertEqual(generation_size(720,1280,.5,128),(512,896))
        self.assertEqual(generation_size(1920,1080,.5,128),(896,512))
        self.assertEqual(generation_size(720,1280,2,128),(1024,1920))
        self.assertEqual(generation_size(1920,1080,4,128),(2688,1536))
        self.assertEqual(generation_size(128,96,.5,128),(768,640),'Small inputs are enlarged to the requested area')
        self.assertEqual(fit_geometry(720,1280,512,896),(512,910,0,7))
        path=self.root/'reference.png';Image.new('RGB',(400,800),'teal').save(path)
        self.assertEqual(picture(path,.3).shape,(793,397,3))
        self.assertEqual(picture(path).shape,(800,400,3),'Captured legacy requests retain their reference size')

    def test_size_changes_invalidate_masks_and_migrate_old_settings(self):
        self.setup_generation();value=self.store.read(self.folder,self.clip)
        for options in ({**DEFAULTS,'video_megapixels':2},{**DEFAULTS,'size_multiple':64}):
            self.assertNotEqual(signature(value['source'],options,value['assets']),value['mask']['key'])
        state=self.folders.read(self.folder)
        state['variants']['clips'][self.clip]['settings']={'megapixels':.3,'model':'10Eros-beta5.safetensors'}
        self.folders.write(state);value=self.store.read(self.folder,self.clip)
        self.assertEqual(value['settings']['video_megapixels'],.5)
        self.assertEqual(value['settings']['model'],'10Eros-beta5.safetensors')

    def test_request_idempotency_retry_and_cancel(self):
        job=self.store.prepare(self.folder,self.clip,'prompt','a'*32)
        self.assertEqual(job,self.store.prepare(self.folder,self.clip,'prompt','a'*32))
        with self.assertRaises(PlanConflict):self.store.save(self.folder,self.clip,{'prompt':'changed'})
        with self.assertRaises(PlanConflict):self.store.prepare(self.folder,self.clip,'mask','b'*32)
        self.store.update(self.folder,self.clip,job['id'],created=0)
        self.assertEqual(self.store.reconcile(self.folder,self.clip,set())['job']['state'],'interrupted')
        retried=self.store.retry(self.folder,self.clip)
        self.assertEqual(retried['id'],job['id']);self.assertNotEqual(retried['prompt_id'],job['prompt_id'])
        self.store.stop(self.folder,self.clip)
        with self.assertRaises(InterruptedError):self.store.run(self.folder,self.clip,'a'*32,workers={'prompt':lambda *args:'must not run'})
        self.assertEqual(self.store.read(self.folder,self.clip)['job']['state'],'stopped')
        self.store.retry(self.folder,self.clip)
        def stopping(*args):self.store.stop(self.folder,self.clip);return 'Do not save a cancelled result'
        with self.assertRaises(InterruptedError):self.store.run(self.folder,self.clip,'a'*32,workers={'prompt':stopping})
        self.assertEqual(self.store.read(self.folder,self.clip)['prompt'],'')

    def test_assets_are_immutable_and_identifiers_are_validated(self):
        value=self.image();path=self.store.asset(self.folder,self.clip,value['assets']['face'])
        self.assertTrue(path.is_file());self.store.remove_asset(self.folder,self.clip,'face');self.assertTrue(path.is_file())
        with self.assertRaises(ValueError):self.store.asset(self.folder,self.clip,'../../secret')
        with self.assertRaises(ValueError):self.store.upload(self.folder,self.clip,'unknown',b'')
        with self.assertRaises(OSError):self.store.upload(self.folder,self.clip,'face',b'not an image')
        with self.assertRaises(ValueError):settings({'mask_time':float('nan')})

    def test_model_inventory_does_not_filter_custom_names_or_open_weights(self):
        names={'diffusion_models':['10Eros-beta5.safetensors','renamed.safetensors'],
               'text_encoders':[DEFAULTS['clip']],'vae':[DEFAULTS['video_vae'],DEFAULTS['audio_vae']],
               'loras':['H3/'+e['lora'] for e in ENGINES.values()]}
        fp=types.SimpleNamespace(get_filename_list=lambda cat:names[cat])
        required=['BFSShotH3Conditioning','LoadSAM2MattingVideoModel','SAM2MattingVideoBackground','SAM3TextPromptSeedMask']
        nd=types.SimpleNamespace(NODE_CLASS_MAPPINGS=dict.fromkeys(required,object))
        with patch.dict('sys.modules',{'folder_paths':fp,'nodes':nd}),patch.object(Path,'open',side_effect=AssertionError('Do not scan weights')):
            caps=capabilities()
        self.assertEqual(caps['models']['model'],names['diffusion_models'])
        self.assertTrue(caps['available']);self.assertTrue(all(caps['engines'].values()))

    def test_custom_checkpoint_validation_is_selected_file_only(self):
        options={**DEFAULTS,'model':'10Eros-beta5.safetensors','engine':'dmad'}
        models={k:[options[k]] for k in ('model','clip','video_vae','audio_vae','body_lora')}
        engine='H3/'+ENGINES['dmad']['lora'];caps={'available':True,'models':models,'engines':{'dmad':engine}}
        selected=[]
        def path(category,name):selected.append((category,name));return self.video
        fp=types.SimpleNamespace(get_full_path_or_raise=path)
        with patch.dict('sys.modules',{'folder_paths':fp}),patch('sam3d_funscript.variant_media.capabilities',return_value=caps),patch('sam3d_funscript.variant_media.validate_checkpoint') as validate:
            result=validate_models(options);validate.assert_called_once_with(self.video)
        self.assertIn(('diffusion_models',options['model']),selected)
        self.assertEqual([name for cat,name in selected if cat=='loras'],[engine])
        self.assertIn('acceleration',result)

    def test_segmentation_preserves_all_frames_and_respects_cuts(self):
        for total in (1,5,24,95,96,97,170,263,400):
            cuts=[51,140];parts=list(segments(total,cuts));cursor=0
            for start,used,length in parts:
                self.assertEqual(cursor,start);cursor+=used
                self.assertEqual((length-5)%17,0);self.assertGreaterEqual(length,used)
                self.assertFalse(any(start<c<start+used for c in cuts))
            self.assertEqual(cursor,total)

    def test_small_proxy_and_scene_scan_are_cached_and_decode_on_grid(self):
        cache=self.root/'cache';noop=lambda:None
        path,info=proxy(self.video,cache,DEFAULTS,noop,lambda s:None);before=path.stat().st_mtime_ns
        self.assertEqual(info['duration'],1.1)
        self.assertEqual(scene_boundaries(path,cache,noop),[])
        with patch('sam3d_funscript.variant_media.command',side_effect=AssertionError('Must reuse scene scan')):
            self.assertEqual(scene_boundaries(path,cache,noop),[])
        size=probe(path,noop);self.assertEqual((size['width'],size['height']),(768,640))
        decoded=frames(path,24,8,size['width'],size['height'],noop)
        self.assertEqual(len(decoded),8)
        self.assertEqual(proxy(self.video,cache,DEFAULTS,noop,lambda s:None)[0].stat().st_mtime_ns,before)
        bigger,_=proxy(self.video,cache,{**DEFAULTS,'video_megapixels':2},noop,lambda s:None)
        self.assertNotEqual(path,bigger);size=probe(bigger,noop)
        self.assertEqual((size['width'],size['height']),(1664,1280))
        legacy,_=proxy(self.video,cache,{'megapixels':.3},noop,lambda s:None)
        self.assertNotEqual(legacy,path);size=probe(legacy,noop)
        self.assertEqual((size['width'],size['height']),(128,96))


if __name__=='__main__':unittest.main()
