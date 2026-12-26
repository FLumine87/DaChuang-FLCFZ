# 大肥鱼走路图集

使用内置 image_gen 工具，以 bigfish-poses.png 为参考生成八帧步行动作。图集为 4 列 × 2 行，实际尺寸 1774×887；在 SVG 中等比映射到 2048×1024，每格按 512×512 显示。透明背景。

移动时顺序播放八帧，朝左时镜像；步频随实际移动速度调整，到达位置后恢复站姿。系统减少动态效果开启时不播放。

## 生成提示词

Edit target: attached DeepSeek Bigfish character sprite sheet. Make ONE production walking-cycle sprite atlas, 4 columns by 2 rows of equal SQUARE cells, transparent alpha background, no text or guides. Preserve EXACT character identity, blue long hair, blue eyes, maid dress, whale apron, whale tail and original illustration style. In EVERY frame character faces RIGHT in a three-quarter SIDE VIEW, visibly WALKING, NOT standing frontal. Full body centered and registered at SAME size and baseline. Eight consecutive chronological frames of ONE smooth looping walk cycle: row1 cells 1 right leg forward heel contact left leg behind toe off, 2 weight down right leg left knee bending, 3 left leg passing lifted knee right leg support, 4 left knee forward raised foot; row2 cells 5 left leg forward heel contact right leg behind toe off, 6 weight down left leg right knee bending, 7 right leg passing lifted knee left leg support, 8 right knee forward raised foot. Both legs clearly visible and SEPARATED during strides; feet lifted during passing frames, arms swing opposite legs, hair dress and tail gently follow gait. Pose eight loops smoothly back to one. Do NOT repeat the same standing pose. No waving, no idle expressions. Fixed camera, no scene, generous transparent margin. Output landscape 2:1 atlas, ideally 2048x1024 with 512x512 cells.
