import { questionnaires as scaleDefinitions } from './questionnaireData';

export type AlertLevel = 'green' | 'yellow' | 'orange' | 'red';

export interface UserProfile {
  name: string;
  age: number;
  gender: string;
  campus: string;
  major: string;
  stage: string;
  emergencyContact: string;
}

export interface QuestionnaireItem {
  id: string;
  name: string;
  description: string;
  questions: number;
  minutes: number;
  target: string;
}

/**
 * 本次筛查的「检索与解释」快照（L1：只存在浏览器本地，不落库）。
 *
 * 为什么要有它：推理/RAG 结果以前只在 03 结果页当场看得到，回到「我的档案」
 * 就只剩分数了。用户 2026-10-14 选定 L1 后，把提交那一刻拿到的东西原样存进记录里，
 * 之后回看能对上当时的口径（服务端真实 / 演示模板 / 没拿到）。
 * 没拿到就存 mode='unavailable' + 原因，绝不补默认值。
 */
export interface ScreeningRetrievalSnapshot {
  /** 快照时间（ISO） */
  at: string;
  /** live=服务端真实推理；mock=服务端演示模式（模板生成）；unavailable=本次没拿到 */
  mode: 'live' | 'mock' | 'unavailable';
  /** mode='unavailable' 时的原因，原样保留接口/网络给的说法 */
  reason?: string;
  /** 命中的相似线索（后端 matched_disorders 原样存，最多留 5 条） */
  matches?: {
    name: string;
    score: number;
    /** 症状画像被命中的比例；纯描述覆盖面，不是患病概率 */
    coverage?: number;
    /** 命中症状的平均特异性（IDF），越高越有指向性 */
    specificity?: number;
    matched_symptoms?: string[];
    matched_triggers?: string[];
  }[];
  /** 报告正文（后端 summary） */
  summary?: string;
  /** 建议与它的由来（后端 recommendations 的 name + reason） */
  advice?: string[];
}

export interface PersonalScreeningRecord {
  id: string;
  questionnaire: string;
  score: number;
  maxScore: number;
  level: AlertLevel;
  status: 'completed' | 'pending';
  moodTag: string;
  date: string;
  /** 精确到分钟的时间戳（合并视图按时间排序用；date 只到日） */
  createdAt?: string;
  /** 逐题作答（题号 → 选项分值）。后端接口以前只回总分，所以是可选的 */
  answers?: Record<number, number>;
  questionnaireVersion?: string;
  answerEncoding?: 'option-index';
  /** 用户自愿补充的一条记录（文字 / 语音 / 图片） */
  supplement?: {
    kind: 'text' | 'audio' | 'image';
    text?: string;
    filename?: string;
    url?: string;
    /**
     * 音频/图片补充的分析描述（上传时由后端或演示引擎返回，例如
     * "对…的模拟分析完成：已完成哈希编码…"）。首页「最近一次输入」与检索页
     * 历史记录都优先展示它；没有就如实回退成文件名，不编造特征描述。
     */
    description?: string;
    /**
     * 哈希检索引擎的分析报告（保存补充时后端同步生成；随记录一起返回）。
     * 首页「最近一次输入」用它展示风险等级与结论；早期数据可能没有。
     */
    analysis?: {
      level: 'green' | 'yellow' | 'orange' | 'red';
      levelLabel?: string;
      conclusion?: string;
      reason?: string;
      alertId?: string | null;
    };
  };
  /** 提交时存下的检索/RAG 快照（L1：浏览器本地） */
  retrieval?: ScreeningRetrievalSnapshot;
}

export type ScreeningRecord = PersonalScreeningRecord;

export interface WarningEvent {
  reviewTrack?: 'routine' | 'safety' | null;
  staleEvidence?: boolean;
  id: string;
  level: AlertLevel;
  title: string;
  reason: string;
  suggestion: string;
  status: 'new' | 'tracking' | 'resolved';
  createdAt: string;
  updatedAt: string;
  /** 该预警对应的筛查编号（公开 id）。合并视图据此把它标到那次筛查上 */
  screeningId?: string | null;
}

// 检索结果的可解释信息（来自后端「动态跨模态哈希检索」引擎）
export interface RetrievalExplain {
  hamming_distance?: number;      // 汉明距离（64 位码）
  hamming_similarity?: number;    // 对称汉明相似度
  asymmetric_score?: number | null; // 非对称距离得分（查询端连续向量 · ±1 码）
  code_hex?: string;              // 该记录的哈希码
  query_code_hex?: string;        // 查询的哈希码
  window?: number;                // 所属时间窗（动态多表）
  shared_themes?: string[];       // 与查询共同命中的主题 = "为什么相似"
  source?: string;                // 索引数据来源：corpus / db / demo
}

export interface RetrievalResult {
  id: string;
  similarity: number;
  modality: 'text' | 'audio' | 'image' | 'multimodal';
  summary: string;
  tags: string[];
  alertLevel: AlertLevel | 'unknown';
  date: string;
  recordId?: string;
  modalityLabel?: string;
  crossModal?: boolean;
  /** 命中单元的真实媒体缩略图（内联 data URL：图像→灰度图，语音→梅尔频谱） */
  media?: string | null;
  /** 媒体形态标识：face48（面部图像）/ speech_pcm16（语音）/ self_report（文本） */
  mediaKind?: string | null;
  /** 媒体真实元数据：文件名 / 来源目录 / 语音的情绪·说话人·发音·时长（非生成文本） */
  mediaMeta?: {
    file?: string;
    dir?: string;
    speaker?: string;
    word?: string;
    emotion?: string;
    duration_sec?: number | null;
    sample_rate?: number | null;
  } | null;
  /** 索引数据来源：corpus-real（真实数据集）/ corpus / db / demo */
  dataSource?: string;
  /** 语料所属数据集名称（真实数据来源标注） */
  dataset?: string;
  emotionLabel?: string | null;
  screeningLabel?: string | null;
  labelSource?: string;
  labelValidity?: string;
  pairingType?: string;
  screeningUsable?: boolean;
  referenceOnly?: boolean;
  labelDescription?: string;
  explain?: RetrievalExplain;
}

// 检索过程信息（候选数 / 探测桶数 / 查询码），用于展示哈希命中情况
export interface RetrievalIndexInfo {
  candidates?: number;
  index_size?: number;
  keys_probed?: number;
  scanned_all?: boolean;
  scoring?: string;
  query_code_hex?: string;
  query_themes?: string[];
  probed_windows?: number[];
  modality_filter?: string | null;
  mode?: string;
  /** 本次查询模态：text / image / audio */
  query_modality?: string;
  /** 本次查询是否携带媒体文件（图像/语音上传） */
  query_media?: boolean;
  /** 索引数据来源：corpus-real / corpus / db / demo */
  data_source?: string;
  /** 语料所属数据集名称 */
  dataset?: string;
}

export interface MoodTrendPoint {
  date: string;
  mood: number;
  stress: number;
  sleep: number;
}

export interface PersonalTimelineEvent {
  date: string;
  type: 'screening' | 'warning' | 'collection' | 'plan';
  title: string;
  detail: string;
  /** 采集类事件（type=collection）的模态：text / audio / image */
  modality?: string;
  /** 该模态的中文名，后端一并给出（文字 / 语音 / 图像） */
  modalityLabel?: string;
}

export const userProfile: UserProfile = {
  name: '林晓',
  age: 21,
  gender: '女',
  campus: '南校区',
  major: '软件工程',
  stage: '大三',
  emergencyContact: '室友-陈悦',
};

/**
 * 「量表填写」页的卡片列表。
 *
 * 这里**不再手写数组** —— 原先写死 4 个（PHQ-9 / GAD-7 / ISI / PSS-10），
 * 后来加了 UCLA-3 / SAS / PSQI，页面上却仍然只显示 4 个，
 * 因为列表和真正的量表定义（data/questionnaireData.ts）是两份数据。
 * 现在统一从 questionnaires 派生：加量表只需改 questionnaireData，
 * 题数、预计时长、关注点都跟着算出来。
 */
export const questionnaireCatalog: QuestionnaireItem[] = scaleDefinitions.map((q) => ({
  id: q.id,
  name: q.name,
  description: q.description,
  questions: q.questions.length,
  // 按每题约 20 秒估算，最少 2 分钟
  minutes: Math.max(2, Math.round(q.questions.length * 0.33)),
  target: q.introduction.measures.slice(0, 2).join('、'),
}));

export const screeningRecords: PersonalScreeningRecord[] = [
  { id: 'ME-SCR-0318', questionnaire: 'PHQ-9', score: 15, maxScore: 27, level: 'orange', status: 'completed', moodTag: '情绪低落', date: '2026-03-18' },
  { id: 'ME-SCR-0316', questionnaire: 'GAD-7', score: 13, maxScore: 21, level: 'orange', status: 'completed', moodTag: '焦虑反复', date: '2026-03-16' },
  { id: 'ME-SCR-0312', questionnaire: 'ISI', score: 17, maxScore: 28, level: 'yellow', status: 'completed', moodTag: '睡眠不稳', date: '2026-03-12' },
  { id: 'ME-SCR-0308', questionnaire: 'PSS-10', score: 21, maxScore: 40, level: 'yellow', status: 'completed', moodTag: '课程压力', date: '2026-03-08' },
  { id: 'ME-SCR-0304', questionnaire: 'PHQ-9', score: 9, maxScore: 27, level: 'yellow', status: 'completed', moodTag: '波动期', date: '2026-03-04' },
  { id: 'ME-SCR-0320', questionnaire: 'GAD-7', score: 0, maxScore: 21, level: 'green', status: 'pending', moodTag: '待完成', date: '2026-03-20' },
];

export const warningEvents: WarningEvent[] = [
  {
    id: 'WARN-0318-A',
    level: 'red',
    title: '连续负性情绪 + 睡眠下降',
    reason: '过去 7 天文本与语音信号均出现高风险特征，且 PHQ-9 上升到 15 分。',
    suggestion: '建议今天完成一次危机自评，并联系可信赖同伴进行陪伴。',
    status: 'tracking',
    createdAt: '2026-03-18 08:40',
    updatedAt: '2026-03-19 21:00',
  },
  {
    id: 'WARN-0316-B',
    level: 'orange',
    title: '焦虑水平持续偏高',
    reason: 'GAD-7 连续两次 >= 10，跨模态哈希检索命中高相似焦虑案例。',
    suggestion: '进行 10 分钟呼吸训练，并将学习任务拆分为 25 分钟番茄钟。',
    status: 'new',
    createdAt: '2026-03-16 22:10',
    updatedAt: '2026-03-16 22:10',
  },
  {
    id: 'WARN-0312-C',
    level: 'yellow',
    title: '睡眠中断风险',
    reason: 'ISI 评分处于中度风险区间，夜间醒来次数增加。',
    suggestion: '晚间 23:30 前停止使用电子屏幕，固定起床时间。',
    status: 'resolved',
    createdAt: '2026-03-12 07:30',
    updatedAt: '2026-03-15 09:00',
  },
];

export const retrievalResults: RetrievalResult[] = [
  {
    id: 'RET-ME-001',
    similarity: 0.93,
    modality: 'multimodal',
    summary: '与历史案例中“期中周压力-睡眠下降-情绪低落”模式高度一致，需提前干预。',
    tags: ['课程压力', '睡眠下降', '情绪耗竭'],
    alertLevel: 'red',
    date: '2026-03-18',
  },
  {
    id: 'RET-ME-002',
    similarity: 0.86,
    modality: 'audio',
    summary: '语音特征显示语速偏慢、停顿增多，和焦虑-疲惫共存模式相似。',
    tags: ['语音平坦', '精神疲劳'],
    alertLevel: 'orange',
    date: '2026-03-16',
  },
  {
    id: 'RET-ME-003',
    similarity: 0.8,
    modality: 'text',
    summary: '日记文本出现“没有动力”“逃避任务”等关键词，匹配中风险抑郁样本。',
    tags: ['回避行为', '动力不足'],
    alertLevel: 'orange',
    date: '2026-03-15',
  },
  {
    id: 'RET-ME-004',
    similarity: 0.74,
    modality: 'image',
    summary: '绘画与情绪色彩分析提示精力感偏低，但社会连接意愿仍存在。',
    tags: ['低唤醒', '社交意愿保留'],
    alertLevel: 'yellow',
    date: '2026-03-11',
  },
];

export const moodTrend: MoodTrendPoint[] = [
  { date: '03-10', mood: 62, stress: 71, sleep: 6.8 },
  { date: '03-11', mood: 58, stress: 74, sleep: 6.5 },
  { date: '03-12', mood: 55, stress: 76, sleep: 6.1 },
  { date: '03-13', mood: 53, stress: 79, sleep: 5.9 },
  { date: '03-14', mood: 49, stress: 83, sleep: 5.5 },
  { date: '03-15', mood: 52, stress: 78, sleep: 6.2 },
  { date: '03-16', mood: 51, stress: 81, sleep: 5.8 },
  { date: '03-17', mood: 47, stress: 85, sleep: 5.3 },
  { date: '03-18', mood: 45, stress: 87, sleep: 5.1 },
  { date: '03-19', mood: 50, stress: 80, sleep: 6.0 },
];

export const warningDistribution = [
  { name: '正常', value: 42, color: '#22c55e' },
  { name: '关注', value: 31, color: '#f59e0b' },
  { name: '警告', value: 18, color: '#f97316' },
  { name: '高危', value: 9, color: '#ef4444' },
];

export const personalTimeline: PersonalTimelineEvent[] = [
  { date: '2026-03-19', type: 'plan', title: '执行今日行动计划', detail: '完成 12 分钟呼吸放松 + 15 分钟轻运动。' },
  { date: '2026-03-18', type: 'warning', title: '触发高风险预警', detail: '模型判断为红色预警，建议启动危机应对流程。' },
  { date: '2026-03-18', type: 'screening', title: '完成 PHQ-9 筛查', detail: '总分 15/27，较上次上升 6 分。' },
  { date: '2026-03-16', type: 'collection', title: '提交语音样本', detail: '录音 3 分 40 秒，用于情感特征分析。' },
  { date: '2026-03-12', type: 'screening', title: '完成 ISI 失眠评估', detail: '总分 17/28，睡眠问题处于中度。' },
];

export const actionPlan = [
  { id: 'PLAN-1', title: '5-4-3-2-1 地面化练习', duration: '8 分钟', status: 'new' as const },
  { id: 'PLAN-2', title: '与朋友进行一次 15 分钟通话', duration: '15 分钟', status: 'tracking' as const },
  { id: 'PLAN-3', title: '睡前情绪日记（3条）', duration: '10 分钟', status: 'resolved' as const },
];

export const ragReport = {
  subject: '林晓',
  date: '2026-03-19',
  summary:
    '基于动态跨模态哈希检索与 RAG 结果，您当前处于“中高风险波动期”，风险主要来自持续学习压力、睡眠剥夺和负性自动思维叠加。通过短周期行为干预与同伴支持，风险有较高概率在 1-2 周内下降。',
  riskLevel: 'high' as const,
  sections: [
    {
      title: '量表变化趋势',
      content:
        'PHQ-9 从 9 分上升到 15 分，GAD-7 从 8 分上升到 13 分，提示抑郁和焦虑并行波动。近 10 天情绪评分持续低于 55，属于需重点关注区间。',
    },
    {
      title: '动态跨模态哈希匹配',
      content:
        '文本、语音、图像三类信号在哈希空间中与高相似案例的平均相似度达到 0.83，且语音与文本的一致性较高。模型提示“压力-睡眠-情绪”链式反应明显。',
    },
    {
      title: 'RAG 生成建议',
      content:
        '结合检索到的相似个体恢复路径，最有效策略是：先稳定睡眠，再降低即时压力峰值，最后逐步恢复社交和学习掌控感。建议按行动计划进行 7 天追踪。',
    },
  ],
  recommendations: [
    '未来 3 天优先保证睡眠时长 >= 6.5 小时',
    '每天固定 1 次 8-12 分钟呼吸或正念练习',
    '将高压任务拆解为 25 分钟可执行清单',
    '若出现持续绝望/自伤想法，立即联系校园心理中心或紧急支持资源',
  ],
};
