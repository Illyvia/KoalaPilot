"""Raylib binding adapter for the offline StarPilot renderer."""

import ctypes
from dataclasses import dataclass

import pyray as rl
import raylib as native


@dataclass
class Gradient:
  colors: list
  stops: list


class ReplayText:
  def __init__(self, font=None):
    self.font = rl.get_font_default() if font is None else font

  def measure(self, text, size):
    bounds = rl.measure_text_ex(self.font, text, size, 0)
    return bounds.x, bounds.y

  def draw(self, text, size, x, y, color):
    rl.draw_text_ex(self.font, text, rl.Vector2(x, y), size, 0, color)


class clip:
  @staticmethod
  def begin_scissor_mode(x, y, width, height):
    rl.begin_scissor_mode(round(x), round(y), round(width), round(height))

  end_scissor_mode = staticmethod(rl.end_scissor_mode)


def path_mode(style):
  mode = style.get("pathMode", "default")
  return "acceleration" if mode == "default" else mode


def lane_color(style, adjacent, default, probability):
  color = style.get("pathEdge" if adjacent else "laneLines")
  if color is None:
    return default
  red, green, blue, alpha = bytes.fromhex(color.removeprefix("#"))
  return rl.Color(red, green, blue, int(max(0.0, min(0.7, probability)) * alpha))


def solid_gradient(color):
  red, green, blue, alpha = bytes.fromhex(color.removeprefix("#"))
  return Gradient([rl.Color(red, green, blue, int(alpha * scale)) for scale in (1.0, 0.55, 0.1)], [0.0, 0.5, 1.0])


class RawRaylib:
  """Call the same native raylib instance that owns the rendering context."""

  def __init__(self, matrix_type):
    self.matrix_type = matrix_type

  def __getattr__(self, name):
    return getattr(native, name)

  @staticmethod
  def _shape(draw, points, count, color):
    address = points if isinstance(points, int) else ctypes.addressof(points)
    vec = native.ffi.cast("Vector2 *", address)
    draw(vec, count, (color.r, color.g, color.b, color.a))

  def DrawTriangleStrip(self, points, count, color):
    self._shape(native.DrawTriangleStrip, points, count, color)

  def DrawTriangleFan(self, points, count, color):
    self._shape(native.DrawTriangleFan, points, count, color)

  def _matrix(self, matrix):
    return self.matrix_type.from_buffer_copy(native.ffi.buffer(native.ffi.addressof(matrix)))

  def rlGetMatrixModelview(self):
    return self._matrix(native.rlGetMatrixModelview())

  def rlGetMatrixTransform(self):
    return self._matrix(native.rlGetMatrixTransform())

  def rlSetMatrixModelview(self, matrix):
    c_matrix = native.ffi.new("Matrix *", tuple(getattr(matrix, field) for field, _ in matrix._fields_))
    native.rlSetMatrixModelview(c_matrix[0])
