"""Desktop model input and history checks with no physical cameras."""
import os
import platform
from unittest.mock import patch

import numpy as np
import pytest

from openpilot.selfdrive.modeld import dmonitoringmodeld as monitoring
from openpilot.selfdrive.modeld import modeld
from openpilot.common.transformations.model import DM_INPUT_SIZE


def test_cabin_luma_uses_stride_and_black_border():
  width, height = DM_INPUT_SIZE
  stride = width + 16
  data = np.full((height, stride), 250, dtype=np.uint8)
  data[:, :width] = np.arange(height, dtype=np.uint8)[:, None]
  warp = monitoring.LumaWarp(width, height, stride)
  transform = np.eye(3, dtype=np.float32)
  np.testing.assert_array_equal(warp(data.ravel(), transform).reshape(height, width), data[:, :width])
  transform[0, 2] = 1.
  shifted = warp(data.ravel(), transform).reshape(height, width)
  np.testing.assert_array_equal(shifted[:, :-1], data[:, 1:width])
  assert (shifted[:, -1] == 16).all()


@pytest.mark.skipif(platform.system() != 'Linux' or platform.machine() != 'x86_64', reason='desktop OpenVINO')
def test_openvino_webcam_history_and_reset():
  with patch.dict(os.environ, MODEL_OPENVINO_DEVICE='CPU'), patch.object(modeld, 'USE_ONNX_RUNTIME', True):
    state = modeld.ModelState(1280, 720, False)
  assert set(state.ort_state) == {'state_img_q', 'state_feat_q', 'state_desire_q'}
  images = {name: np.full(state.frame_copy_size, 128, dtype=np.uint8) for name in state.vision_input_names}
  transforms = dict.fromkeys(images, np.eye(3, dtype=np.float32))
  pulse = np.zeros(modeld.ModelConstants.DESIRE_LEN, dtype=np.float32)
  pulse[1] = 1.
  inputs = {'desire_pulse': pulse, 'traffic_convention': np.array([1., 0.]), 'action_t': np.array([.2, .3])}
  for first in (True, False):
    result = state.run(images, transforms, inputs)
    assert np.isfinite(result['plan']).all()
    assert all(np.isfinite(value).all() for value in state.ort_state.values())
    assert state.npy['desire'].ravel()[1] == float(first)
    assert state.ort_state['state_desire_q'].any()
  state.warmup()
  assert not state.prev_desire.any()
  assert not state.packed_input.any()
  assert all(not value.any() for value in state.ort_state.values())
