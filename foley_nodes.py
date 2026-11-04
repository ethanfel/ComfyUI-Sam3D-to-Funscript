"""Execute Foley in ComfyUI's normal queue, never in an HTTP/GPU thread."""
from pathlib import Path
from .motion_app.runtime import output_root as workspace_output_root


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
        from .motion_app.worker_proxy import require_controller
        require_controller()
        import folder_paths
        import comfy.model_management
        from .sam3d_funscript.foley import FoleyStore
        result = FoleyStore(workspace_output_root(folder_paths)).run(
            folder, clip, request_id, interrupt=comfy.model_management.throw_exception_if_processing_interrupted)
        return {'ui':{'text':[result['job']['progress']]},'result':(result['job']['progress'],)}


class S3F_SpeechBatch:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {key: ('STRING', {'default':''}) for key in ('folder','request_id')}}

    RETURN_TYPES = ('STRING',)
    FUNCTION = 'run'
    CATEGORY = 'Sam3D-to-Funscript/Foley'
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs): return float('nan')

    def run(self, folder, request_id):
        from .motion_app.worker_proxy import require_controller
        require_controller()
        import folder_paths
        import comfy.model_management
        from .sam3d_funscript.speech_batch import SpeechBatch
        result = SpeechBatch(workspace_output_root(folder_paths)).run(
            folder, request_id, interrupt=comfy.model_management.throw_exception_if_processing_interrupted)
        return {'ui':{'text':[result['progress']]},'result':(result['progress'],)}
