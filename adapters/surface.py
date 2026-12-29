"""Test-only analytic surface. No identity, trained weights or project assets."""
import numpy as np
from PIL import Image


def render(model, view, clay):
    # Orthographic ray intersections with an ellipsoid, rotated around Y.
    angle = np.radians(view["yaw"])
    c, s = np.cos(angle), np.sin(angle)
    y, x = np.mgrid[-1.25:1.25:240j, -1.25:1.25:240j]
    a, b = model["width"], model["depth"]
    A = (s/a)**2 + (c/b)**2
    B = c*s*x*(b**-2 - a**-2)
    C = (c*x/a)**2 + (s*x/b)**2 + y*y - 1
    disc = B*B - A*C
    z = (-B + np.sqrt(np.maximum(0, disc))) / A
    u, w = c*x-s*z, s*x+c*z
    nx, ny, nz = c*u/a**2+s*w/b**2, y, -s*u/a**2+c*w/b**2
    length = np.sqrt(nx*nx+ny*ny+nz*nz)
    light = np.maximum(0, (-.45*nx-.52*ny+.72*nz)/np.maximum(length, 1e-9))
    colour = np.array([190]*3 if clay else [model["tone"],152,105])
    rgb = (.24 + .76*light[...,None])*colour
    rgb[disc<0] = [26,31,42]
    return Image.fromarray(rgb.astype("uint8"))
