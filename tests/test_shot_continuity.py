from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
import pytest

from sam3d_funscript import image_scene, shot_continuity


def test_verified_cut_skips_the_model():
    request = Mock()
    with patch.object(shot_continuity, 'detect_cuts', return_value={'times_ms': [450]}):
        result = shot_continuity.check_shot({}, {'start_ms': 100, 'end_ms': 600}, Path('.'), {},
                                            lambda: None, lambda _: None, request)
    assert result['status'] == 'cut'
    request.assert_not_called()


@pytest.mark.parametrize('reply, status', [('{"status":"continuous","reason":"One panning view"}', 'continuous'),
                                         ('{"status":"cut","reason":"New viewpoint"}', 'cut'),
                                         ('{}', 'uncertain'), ('invalid', 'uncertain')])
def test_source_only_check_uses_first_and_last_vfr_images(reply, status):
    request = Mock(return_value={'choices': [{'message': {'content': reply}}]})
    frames = [(ts, np.full((12, 12, 3), ts % 200, np.uint8)) for ts in (100, 160, 240, 550, 567)]
    with patch.object(shot_continuity, 'detect_cuts', return_value={'times_ms': []}), \
         patch.object(shot_continuity, 'small_frames', return_value=iter(frames)):
        result = shot_continuity.check_shot({}, {'start_ms': 100, 'end_ms': 600}, Path('.'), {},
                                            lambda: None, lambda _: None, request)
    assert result['status'] == status
    content = request.call_args.args[0]['messages'][1]['content']
    labels = [part['text'] for part in content if part['type'] == 'text']
    assert labels[0] == '0.100 s' and labels[-1] == '0.567 s'
    assert len(labels) == len(set(labels))


@pytest.mark.parametrize('verdict, visible, expected', [('continuous', True, True), ('cut', True, False),
                                                       ('uncertain', True, False), ('continuous', False, False)])
def test_disputed_annotation_requires_confirmation_and_valid_landmarks(verdict, visible, expected):
    info = {'source': {'path': 'test.mp4'}, 'width': 320, 'height': 240}
    shot = {'start_ms': 0, 'end_ms': 1000}
    point = {'point': [500, 300], 'confidence': .95}
    raw = {'sample': 0, 'scene': 'hand_motion', 'motion': 'repeated', 'signal': 'auto', 'single_shot': False,
           'target': {**point, 'kind': 'hand'} if visible else None, 'reference': {**point, 'point': [700, 750], 'kind': 'pelvis'},
           'reason': 'visible displacement'}
    with TemporaryDirectory() as work, patch.object(image_scene, 'fingerprint', return_value=info['source']), \
         patch.object(image_scene, 'sample_frames', return_value=[{'at_ms': 0, 'frame': 0, 'image': b'test'}]), \
         patch.object(image_scene, 'motion_samples', create=True, return_value=[{'at_ms': 0, 'frame': 0, 'image': b'test'}]), \
         patch.object(image_scene, 'locate_scene', return_value=raw), \
         patch.object(shot_continuity, 'check_shot', return_value={'status': verdict, 'reason': 'test evidence'}):
        doc = image_scene.analyze_scene(info, shot, work, {}, {}, check=lambda: None, progress=lambda _: None)
    assert bool(doc['target']) == expected
    assert doc['single_shot'] == (verdict == 'continuous')
    assert doc['shot_check']['status'] == verdict
