"""使用 MediaPipe Pose Landmarker 偵測上傳圖片中的人體骨架。

啟動方式：streamlit run "mediapipe example/body_detect.py"
"""

from pathlib import Path
import os
import urllib.request

import mediapipe as mp
import numpy as np
import streamlit as st
from PIL import Image, ImageDraw, ImageOps
from mediapipe.tasks import python
from mediapipe.tasks.python import vision


MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    "pose_landmarker_lite/float16/1/pose_landmarker_lite.task"
)
MODEL_FILENAME = "pose_landmarker_lite.task"

# MediaPipe Pose 的標準骨架連線（每個端點皆為 0–32 的 landmark 編號）。
POSE_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8),
    (9, 10), (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21),
    (17, 19), (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20),
    (11, 23), (12, 24), (23, 24), (23, 25), (25, 27), (27, 29), (29, 31),
    (27, 31), (24, 26), (26, 28), (28, 30), (30, 32), (28, 32),
)


def get_model_path() -> Path:
    """取得快取的 Pose Landmarker 模型；首次使用時下載。"""
    cache_root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache"))
    model_dir = cache_root / "mediapipe"
    model_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / MODEL_FILENAME

    if not model_path.exists():
        temporary_path = model_path.with_suffix(".download")
        try:
            urllib.request.urlretrieve(MODEL_URL, temporary_path)
            temporary_path.replace(model_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    return model_path


@st.cache_resource
def create_pose_landmarker(model_path: str):
    """建立可重複使用的 MediaPipe Tasks Pose Landmarker。"""
    options = vision.PoseLandmarkerOptions(
        base_options=python.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.IMAGE,
        num_poses=5,
        min_pose_detection_confidence=0.5,
        min_pose_presence_confidence=0.5,
        min_tracking_confidence=0.5,
    )
    return vision.PoseLandmarker.create_from_options(options)


def draw_pose(image: Image.Image, pose_landmarks) -> Image.Image:
    """將偵測到的骨架線條與關節畫在圖片上。"""
    result = image.copy()
    draw = ImageDraw.Draw(result)
    width, height = result.size
    line_width = max(2, min(width, height) // 250)
    radius = max(3, line_width + 1)
    for landmarks in pose_landmarks:
        points = []
        for landmark in landmarks:
            point = (
                round(landmark.x * (width - 1)),
                round(landmark.y * (height - 1)),
            )
            points.append(point)

        for start, end in POSE_CONNECTIONS:
            first = landmarks[start]
            second = landmarks[end]
            if (getattr(first, "visibility", 1.0) or 0.0) >= 0.35 and (
                getattr(second, "visibility", 1.0) or 0.0
            ) >= 0.35:
                draw.line((points[start], points[end]), fill=(0, 255, 120), width=line_width)

        for landmark, (x, y) in zip(landmarks, points):
            if (getattr(landmark, "visibility", 1.0) or 0.0) >= 0.35:
                draw.ellipse(
                    (x - radius, y - radius, x + radius, y + radius),
                    fill=(255, 70, 70),
                    outline=(255, 255, 255),
                    width=max(1, line_width // 2),
                )
    return result


def detect_and_draw(image: Image.Image) -> tuple[Image.Image, int]:
    """執行圖片模式的人體偵測並回傳疊圖與偵測人數。"""
    model_path = get_model_path()
    landmarker = create_pose_landmarker(str(model_path))
    rgb_image = np.asarray(image.convert("RGB"))
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_image)
    detection_result = landmarker.detect(mp_image)

    if not detection_result.pose_landmarks:
        return image.copy(), 0

    return draw_pose(image, detection_result.pose_landmarks), len(
        detection_result.pose_landmarks
    )


def main() -> None:
    st.set_page_config(page_title="人體骨架偵測", page_icon="🧍", layout="wide")
    st.title("人體骨架偵測")
    st.write("載入一張圖片，使用 MediaPipe Pose Landmarker 偵測並標示人體骨架。")

    uploaded_file = st.file_uploader(
        "載入圖片",
        type=("jpg", "jpeg", "png", "webp"),
        accept_multiple_files=False,
        help="選擇一張 JPG、PNG 或 WebP 圖片。",
    )

    st.divider()
    left_column, right_column = st.columns(2)

    if uploaded_file is None:
        left_column.subheader("原始圖片")
        left_column.info("請先按「載入圖片」選擇一張圖片。")
        right_column.subheader("人體骨架偵測結果")
        right_column.info("偵測結果會顯示在這裡。")
        return

    try:
        image = ImageOps.exif_transpose(Image.open(uploaded_file)).convert("RGB")
    except (OSError, ValueError) as error:
        st.error(f"無法讀取這張圖片：{error}")
        return

    left_column.subheader("原始圖片")
    left_column.image(image, use_container_width=True)
    right_column.subheader("人體骨架偵測結果")

    try:
        with st.spinner("正在偵測人體骨架…首次使用時會先下載模型。"):
            result_image, person_count = detect_and_draw(image)
        right_column.image(result_image, use_container_width=True)
        if person_count:
            right_column.success(f"偵測到 {person_count} 個人體姿勢。")
        else:
            right_column.warning("沒有偵測到人體姿勢，已顯示原始圖片。")
    except Exception as error:
        right_column.error(f"人體骨架偵測失敗：{error}")


if __name__ == "__main__":
    main()
