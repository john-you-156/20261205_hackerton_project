"""좌표 변환: 4점 원근 보정, 정규화 좌표 ↔ 픽셀, 통과선 띠(band) 영역."""
import math

import cv2
import numpy as np


def order_quad(pts):
    """임의 순서 4점 → 좌상, 우상, 우하, 좌하."""
    pts = np.asarray(pts, dtype=np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )


def compute_warp(norm_pts, raw_w, raw_h, out_width):
    """모니터 화면(또는 CCTV 분할 화면 한 칸) 4점을 반듯한 직사각형으로 편다."""
    src = order_quad([(x * raw_w, y * raw_h) for x, y in norm_pts])
    tl, tr, br, bl = src
    width = max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))
    height = max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))
    if width < 10 or height < 10:
        return None, None
    scale = out_width / width
    out_w = int(round(out_width)) // 2 * 2
    out_h = max(2, int(round(height * scale)) // 2 * 2)
    dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(src, dst)
    return matrix, (out_w, out_h)


def halve(frame, n):
    """정수배(1/2) 축소를 n 번 — OpenCV 빠른 경로라 고해상도에서 바로 줄이는 것보다 2배쯤 빠르다."""
    for _ in range(n):
        frame = cv2.resize(frame, (frame.shape[1] // 2, frame.shape[0] // 2), interpolation=cv2.INTER_AREA)
    return frame


def shrink(frame, size):
    """고해상도 영상을 size(w, h)로 빠르게 축소: 1/2 씩 먼저 줄인 뒤 마지막에 INTER_AREA."""
    w, h = size
    fh, fw = frame.shape[:2]
    n = 0
    while (fw >> (n + 1)) >= w and (fh >> (n + 1)) >= h:
        n += 1
    frame = halve(frame, n)
    if (frame.shape[1], frame.shape[0]) != (w, h):
        interp = cv2.INTER_AREA if frame.shape[1] > w else cv2.INTER_LINEAR
        frame = cv2.resize(frame, (w, h), interpolation=interp)
    return frame


def scaled_size(raw_w, raw_h, out_width):
    out_w = int(out_width) // 2 * 2
    out_h = max(2, int(round(raw_h * out_w / max(1, raw_w))) // 2 * 2)
    return out_w, out_h


def to_px(norm_pts, w, h):
    return np.array([[x * w, y * h] for x, y in norm_pts], dtype=np.float32)


def poly_mask(norm_pts, w, h):
    mask = np.zeros((h, w), np.uint8)
    pts = np.round(to_px(norm_pts, w, h)).astype(np.int32)
    cv2.fillPoly(mask, [pts], 255)
    return mask


def line_frame(p1, p2):
    """선분 방향 단위벡터 d 와 A쪽 법선 n."""
    p1 = np.asarray(p1, np.float32)
    p2 = np.asarray(p2, np.float32)
    d = p2 - p1
    length = float(np.linalg.norm(d))
    if length < 1e-6:
        return None, None, 0.0
    d = d / length
    n = np.array([d[1], -d[0]], np.float32)  # 화면 기준 p1→p2 진행방향의 왼쪽 = A
    return d, n, length


def band_poly(p1, p2, off_from, off_to, extend=0.0):
    """선분을 법선 방향으로 off_from~off_to 만큼 띄운 사각형(픽셀)."""
    d, n, _ = line_frame(p1, p2)
    if d is None:
        return None
    a = np.asarray(p1, np.float32) - d * extend
    b = np.asarray(p2, np.float32) + d * extend
    quad = np.array([a + n * off_from, b + n * off_from, b + n * off_to, a + n * off_to])
    return np.round(quad).astype(np.int32)


def line_bands(p1_px, p2_px, frame_h):
    """통과선 판정용 3개 띠: 중앙(선 위), A쪽, B쪽."""
    thick = max(3.0, frame_h * 0.018)
    side = thick * 3.0
    gap = thick * 0.5
    center = band_poly(p1_px, p2_px, -thick, thick)
    side_a = band_poly(p1_px, p2_px, thick + gap, thick + gap + side)
    side_b = band_poly(p1_px, p2_px, -(thick + gap), -(thick + gap + side))
    return center, side_a, side_b


def dist_point_segment(p, a, b):
    p, a, b = (np.asarray(v, np.float32) for v in (p, a, b))
    ab = b - a
    denom = float(ab @ ab)
    if denom < 1e-9:
        return float(np.linalg.norm(p - a))
    t = max(0.0, min(1.0, float((p - a) @ ab) / denom))
    return float(np.linalg.norm(p - (a + t * ab)))


def arrow_points(p1_px, p2_px, towards_a, length):
    """선 중앙에서 허용 방향을 가리키는 화살표 시작·끝점."""
    d, n, _ = line_frame(p1_px, p2_px)
    if d is None:
        return None
    mid = (np.asarray(p1_px, np.float32) + np.asarray(p2_px, np.float32)) / 2
    direction = n if towards_a else -n
    start = mid - direction * length * 0.5
    end = mid + direction * length * 0.5
    return tuple(int(v) for v in start), tuple(int(v) for v in end)


def angle_deg(p1, p2):
    return math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))
