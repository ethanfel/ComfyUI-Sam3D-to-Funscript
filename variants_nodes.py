"""Native queue entry for the Video variants tab."""
from pathlib import Path
from .motion_app.runtime import output_root as workspace_output_root


class S3F_VideoVariant:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {key: ('STRING', {'default': ''}) for key in ('folder', 'clip', 'request_id')}}

    RETURN_TYPES = ('STRING',)
    FUNCTION = 'run'
    CATEGORY = 'Sam3D-to-Funscript/Video variants'
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs): return float('nan')

    def run(self, folder, clip, request_id):
        from .motion_app.worker_proxy import require_controller
        require_controller()
        import folder_paths
        import comfy.model_management
        from .sam3d_funscript.variants import VariantStore
        value = VariantStore(workspace_output_root(folder_paths)).run(
            folder, clip, request_id, interrupt=comfy.model_management.throw_exception_if_processing_interrupted)
        return {'ui': {'text': [value['job']['progress']]}, 'result': (value['job']['progress'],)}
