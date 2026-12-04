# 短腿版大肥鱼

依据用户确认的短腿样板制作，使用内置 image_gen 工具。原始图片和旧图集保留，新版本接入 AiCompanionBot。

- bigfish-poses-short.png：六种表情，3 列 × 2 行。
- bigfish-walk-short.png：八帧走路，4 列 × 2 行，短腿小步幅。
- 站姿与走路脚底对齐；漫游步频按缩短后的步幅与移动速度计算。

## 表情图集提示词

Edit target: approved SHORT LEGGED Bigfish character reference attached. Produce one transparent sprite atlas, EXACT 3 columns x 2 rows equal square cells, no labels/text, landscape 3:2. ALL characters MUST match the approved squat short-leg proportions: visible legs from skirt hem through shoes only 12-14% of total height, short stubby legs, large head, compact dress and body. Do not lengthen legs. Preserve blue hair, blue eyes, maid headband, ribbons, whale apron and tail, blue white clothes, polished illustration style. Full bodies identical scale, head height and feet baseline registered to same position in every square cell, transparent padding around all silhouettes. Six poses row-major: 0 neutral front arms at sides eyes open, 1 exact same neutral pose eyes closed blinking, 2 happy waving one hand, 3 head slightly tilted listening with hand cupped by ear, 4 thinking finger on chin eyes glancing up, 5 delighted closed eyes hands together at chest. Hair and whale tail stay above feet. No background, no shadow, genuine transparent alpha. Keep the proportions of the attached APPROVED SAMPLE, not a generic tall chibi.

## 走路图集提示词

Edit target: attached approved SHORT-LEG Bigfish sample. Create ONE seamless walking cycle sprite atlas, EXACT 4 columns x 2 rows equal square cells, transparent alpha, no text or guides. ALL frames must preserve approved squat proportions: large head, compact dress, SHORT STUBBY LEGS with visible legs INCLUDING shoes only 12-14% of total character height. NEVER lengthen legs when stepping; small short steps, knees slightly bent. Preserve exact blue hair, blue eyes, white maid headband, bows, whale apron, blue white dress, whale tail and rendering style. Every frame full body facing RIGHT in three-quarter SIDE view, same scale, head top and grounded foot baseline registered. Eight chronological frames row-major: 0 right leg forward heel contact left leg behind toe off; 1 weight on right foot left knee bending; 2 left leg passing slightly lifted right leg supports; 3 left knee forward raised foot; 4 left leg forward heel contact right leg behind toe off; 5 weight on left foot right knee bending; 6 right leg passing slightly lifted left leg supports; 7 right knee forward raised foot, looping smoothly back to 0. Feet clearly move independently, arms swing opposite legs, tail and hair follow through. Keep feet small, stride short and adorable, no running, no big lunges, no waving, no frontal standstill. Do not draw long shins or thighs. Hair/tail above ground. Roomy transparent margins. Output landscape 2:1, 2048x1024 if possible.
