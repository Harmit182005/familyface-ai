#!/bin/sh
# Downloads the two open-source OpenCV Zoo face models (~39 MB) into backend/models.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)/models"
mkdir -p "$DIR" && cd "$DIR"
curl -fL -o face_detection_yunet_2023mar.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
curl -fL -o face_recognition_sface_2021dec.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx
