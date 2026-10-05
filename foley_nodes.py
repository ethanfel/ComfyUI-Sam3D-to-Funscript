"""Execute Foley in ComfyUI's normal queue, never in an HTTP/GPU thread."""
from pathlib import Path


class S3F_FoleyGenerate:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {key: ('STRING', {'default':''}) for key in ('folder','clip','request_id')}}

    RETURN_TYPES = ('STRING',)
    FUNCTION = 'run'
    CATEGORY = 'Sam3D-to-Funscript/Foley'
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs): return float('nan')

    def run(self, folder, clip, request_id):
        import folder_paths
        import comfy.model_management
        from .sam3d_funscript.foley import FoleyStore
        result = FoleyStore(Path(folder_paths.get_output_directory())/'sam3d_funscript').run(
            folder, clip, request_id, interrupt=comfy.model_management.throw_exception_if_processing_interrupted)
        return {'ui':{'text':[result['job']['progress']]},'result':(result['job']['progress'],)}
