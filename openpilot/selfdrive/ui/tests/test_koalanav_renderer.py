from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import raylib_nb as rl

from openpilot.selfdrive.ui.onroad.koalanav_renderer import KoalaNavRenderer


def test_turn_projection_keeps_the_route_on_the_correct_side_of_the_camera():
  renderer = KoalaNavRenderer.__new__(KoalaNavRenderer)
  renderer._desktop_layout = True
  renderer.set_transform(np.array([[400.0, 600.0, 0.0], [200.0, 0.0, 600.0], [1.0, 0.0, 0.0]]))
  rect = rl.Rectangle(80, 20, 800, 400)

  left = renderer._project(20.0, 2.0, 1.5, rect)
  right = renderer._project(20.0, -2.0, 1.5, rect)
  assert left is not None and right is not None
  assert (left.x, left.y) == (420.0, 265.0)
  assert (right.x, right.y) == (540.0, 265.0)
  assert renderer._project(-1.0, 0.0, 1.5, rect) is None


def test_desktop_instruction_requires_a_plan_from_this_drive():
  renderer = KoalaNavRenderer.__new__(KoalaNavRenderer)
  renderer._desktop_layout = True
  plan = SimpleNamespace(enabled=True, shadowPathValid=False, instructionValid=True)
  rect = rl.Rectangle(0, 0, 960, 540)
  with patch("openpilot.selfdrive.ui.onroad.koalanav_renderer.ui_state") as state, \
       patch.object(renderer, "_draw_desktop_instruction") as show:
    state.sm.__getitem__.return_value = plan
    state.sm.all_checks = Mock(return_value=True)
    state.received_since_started.return_value = False
    renderer._render(rect)
    show.assert_not_called()
    state.received_since_started.assert_called_once_with("koalaNavPlan")
    state.received_since_started.return_value = True
    renderer._render(rect)
    show.assert_called_once_with(rect, plan)
    state.sm.all_checks.return_value = False
    renderer._render(rect)
    show.assert_called_once()
