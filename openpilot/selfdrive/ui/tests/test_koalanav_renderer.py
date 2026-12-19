import numpy as np
import pyray as rl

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
