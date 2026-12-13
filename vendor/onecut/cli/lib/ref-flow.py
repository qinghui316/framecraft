"""Optional optical flow for om ref. Frames arrive as a packed grayscale stream."""

import json
import sys

import cv2
import numpy as np


def matching_error(previous, frame, flow, grid_x, grid_y):
    mapped = cv2.remap(frame, grid_x + flow[..., 0], grid_y + flow[..., 1], cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    return cv2.absdiff(previous, mapped)[4:-4, 4:-4].mean()


def summarize(frames, scale_x, scale_y, cuts, use_dis=False):
    cv2.setNumThreads(1)
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM) if use_dis else None
    if dis is not None:
        # QA already decodes thumbnails. Refining their finest level preserves small, repeated details.
        dis.setFinestScale(0)
        grid_y, grid_x = np.indices(frames.shape[1:], dtype=np.float32)
    speeds, smear = [], []
    for index, (previous, frame) in enumerate(zip(frames, frames[1:]), 1):
        if index in cuts or cv2.absdiff(previous, frame).mean() < 0.15:
            speeds.append(0.0)
            continue
        flow = cv2.calcOpticalFlowFarneback(previous, frame, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        if dis is not None:
            fast_flow = dis.calc(previous, frame, None)
            # A repeated texture can match a neighbouring copy. Prefer the local estimate when a wider
            # search does not materially improve the alignment.
            if matching_error(previous, frame, fast_flow, grid_x, grid_y) < 0.8 * matching_error(
                previous, frame, flow, grid_x, grid_y
            ):
                flow = fast_flow
        dx, dy = flow[..., 0], flow[..., 1]
        gx = cv2.Sobel(frame, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(frame, cv2.CV_32F, 0, 1, ksize=3)
        magnitude = np.hypot(dx, dy)
        moving = (np.hypot(gx, gy) >= 20) & (magnitude >= 0.25)
        if np.count_nonzero(moving) < 8:
            speeds.append(0.0)
            continue
        speed = float(np.percentile(np.hypot(dx[moving] * scale_x, dy[moving] * scale_y), 80))
        speeds.append(speed)
        fast = moving & (magnitude >= max(0.8, np.percentile(magnitude[moving], 70)))
        if np.count_nonzero(fast) >= 8:
            ux, uy = dx[fast] / magnitude[fast], dy[fast] / magnitude[fast]
            along = np.abs(gx[fast] * ux + gy[fast] * uy).mean()
            across = np.abs(gy[fast] * ux - gx[fast] * uy).mean()
            if across >= 1:
                smear.append(float(along / across))

    # Integrate contiguous motion runs, retaining one sample per time step.
    actions, moves, start = [], [], 0
    floor = max(0.5, max(speeds, default=0) * 0.025)
    for end, speed in enumerate([*speeds, 0.0]):
        if speed >= floor:
            continue
        action = np.array(speeds[start:end])
        if len(action) >= 3:
            travel = action.cumsum()
            target = 0.8 * travel[-1]
            hit = int(np.searchsorted(travel, target))
            before = travel[hit - 1] if hit else 0
            t80 = (hit + (target - before) / action[hit]) / len(action)
            actions.append((t80, float(travel[-1])))
            moves.append({
                'startFrame': int(start),
                'endFrame': int(end),
                'travelPx': round(float(travel[-1]), 2),
                'peakPx': round(float(action.max()), 2),
                't80': round(float(t80), 3),
            })
        start = end + 1
    total = sum(distance for _, distance in actions)
    return {
        'peakPxPerFrame': round(max(speeds, default=0), 3),
        't80Median': round(float(np.median([t for t, _ in actions])), 3) if actions else None,
        'softShare': round(sum(distance for t, distance in actions if t >= 0.55) / total, 3) if total else None,
        'smearMedian': round(float(np.median(smear)), 3) if smear else None,
        'fastFrames': int(sum(1 for s in speeds if s >= 16.0)),
        'moves': moves,
    }


width, height, source_width, source_height = map(int, sys.argv[1:5])
cut_frames = set(map(int, filter(None, sys.argv[5].split(','))))
pixels = np.frombuffer(sys.stdin.buffer.read(), dtype=np.uint8).reshape(-1, height, width)
print(json.dumps(summarize(pixels, source_width / width, source_height / height, cut_frames, "dis" in sys.argv[6:]),
                 allow_nan=False))
