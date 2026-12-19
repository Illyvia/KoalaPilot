import raylib_nb as rl

from openpilot.common.hardware import PC
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.widgets import Widget


class PhoneImuIcon(Widget):
  def __init__(self):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, 34, 48))
    self.set_visible(PC)
    self.set_enabled(False)

  def _render(self, _):
    r = self.rect
    scale = min(r.width / 34, r.height / 48)
    x = r.x + (r.width - 34 * scale) / 2
    y = r.y + (r.height - 48 * scale) / 2
    color = rl.Color(23, 216, 141, 255) if ui_state.phone_imu_connected else rl.Color(160, 166, 176, 255)

    body = rl.Rectangle(x + 4 * scale, y + 4 * scale, 26 * scale, 40 * scale)
    rl.draw_rectangle_rounded_lines_ex(body, 0.36, 8, 3 * scale, color)
    speaker = rl.Rectangle(x + 12 * scale, y + 10 * scale, 10 * scale, 2.5 * scale)
    rl.draw_rectangle_rounded(speaker, 1.0, 6, color)
    rl.draw_circle_v(rl.Vector2(x + 17 * scale, y + 37 * scale), 2 * scale, color)
