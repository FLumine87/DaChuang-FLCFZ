import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Activity,
  BellRing,
  ChartLine,
  Check,
  ChevronDown,
  FileChartColumn,
  FilePenLine,
  House,
  ListPlus,
  Mic,
  Moon,
  ScanFace,
  Search,
  Sun,
} from 'lucide-react';
import Aurora from '../components/Aurora';
import { useTheme } from '../hooks/useTheme';
import './mobile-landing.css';

/* 章节顺序即阅读顺序，底部翻页按这个数组找「下一章 / 上一章」。 */
const CHAPTER_NAMES = ['平台简介', '核心技术', '状态评估', '预警处置', '隐私安全'];

/* 眉标槽位：第一章按定稿省去眉标，但槽位保留 —— 五章标题因此从同一行开始。 */
const KICKERS = ['平台概览', '关键技术与方法', '评估维度', '预警机制', '隐私安全'];

/**
 * 移动端「了解平台」—— 五章竖向介绍。
 *
 * 交互（对齐最新渲染图与动效原型）：
 *   · 竖向滚动为主，y proximity 轻吸附，每章起点对齐
 *   · 底部只放「下一章」的名字与细箭头；末章改为回看「预警处置」
 *   · 每章首次稳定进入（可见 ≥65%）时播放一次分层入场，回看不再重播
 *   · 顶栏固定：品牌 + 主页 + 主题；两控件各一个细线小框，中间一条短竖线
 *
 * 路由：/intro。主页按钮用 replace 回 /，避免「首页 ↔ 介绍页」在系统返回时来回弹。
 */
export default function MobileIntroPage() {
  const navigate = useNavigate();
  const { theme, toggleTheme } = useTheme();
  const dark = theme === 'dark';

  const scrollerRef = useRef<HTMLDivElement>(null);
  const chaptersRef = useRef<HTMLElement[]>([]);
  const visitedRef = useRef<Set<number>>(new Set());
  const [current, setCurrent] = useState(0);

  const play = useCallback((index: number) => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const chapter = chaptersRef.current[index];
    if (!chapter) return;
    chapter.classList.remove('is-entering');
    void chapter.offsetHeight;
    chapter.classList.add('is-entering');
  }, []);

  const activate = useCallback(
    (index: number) => {
      setCurrent(index);
      if (visitedRef.current.has(index)) return;
      visitedRef.current.add(index);
      play(index);
    },
    [play],
  );

  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller) return;

    const chapters = Array.from(scroller.querySelectorAll<HTMLElement>('.mi-chapter'));
    chaptersRef.current = chapters;

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.find((entry) => entry.intersectionRatio >= 0.65);
        if (visible) activate(chapters.indexOf(visible.target as HTMLElement));
      },
      { root: scroller, threshold: 0.65 },
    );

    visitedRef.current.add(0);
    play(0);
    chapters.forEach((chapter) => observer.observe(chapter));
    return () => observer.disconnect();
  }, [activate, play]);

  /* 每章都装得下一屏时才开启「一滑一页」的强制吸附；
     一旦某章比视口高（小屏 / 系统大字号），自动退回普通滚动，避免看不全。 */
  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller) return;

    const apply = () => {
      const height = scroller.clientHeight;
      const chapters = Array.from(scroller.querySelectorAll<HTMLElement>('.mi-chapter'));
      const allFit = chapters.every((chapter) => chapter.scrollHeight <= height + 4);
      scroller.classList.toggle('is-paging', allFit);
    };

    apply();
    const observer = new ResizeObserver(apply);
    observer.observe(scroller);
    const chapters = scroller.querySelectorAll<HTMLElement>('.mi-chapter');
    chapters.forEach((chapter) => observer.observe(chapter));
    window.addEventListener('resize', apply);

    return () => {
      observer.disconnect();
      window.removeEventListener('resize', apply);
    };
  }, []);

  const isLast = current === CHAPTER_NAMES.length - 1;
  const targetIndex = isLast ? current - 1 : current + 1;

  const goToChapter = (index: number) => {
    const chapter = chaptersRef.current[index];
    if (!chapter) return;
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    scrollerRef.current?.scrollTo({
      top: chapter.offsetTop,
      behavior: reduce ? 'auto' : 'smooth',
    });
  };

  return (
    <div className="mi-page">
      <Aurora variant="calm" />

      <header className="mi-bar">
        <div className="mi-brand">
          <span className="mi-mark">
            <Activity aria-hidden="true" />
          </span>
          <span>了解平台</span>
        </div>

        <div className="mi-actions">
          <button
            type="button"
            className="mi-frame-button"
            onClick={() => navigate('/', { replace: true })}
            aria-label="返回主页"
          >
            <House aria-hidden="true" />
            <span>主页</span>
          </button>
          <span className="mi-action-divider" aria-hidden="true" />
          <button
            type="button"
            className="mi-frame-button"
            onClick={toggleTheme}
            aria-label={dark ? '切换到浅色模式' : '切换到深色模式'}
            title={dark ? '浅色模式' : '深色模式'}
          >
            {dark ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}
          </button>
        </div>
      </header>

      <div className="mi-scroll" ref={scrollerRef} aria-label="平台介绍章节">
        {/* 一、平台简介 */}
        <section className="mi-chapter mi-overview" aria-labelledby="mi-overview-title">
          <p className="mi-kicker">{KICKERS[0]}</p>
          <h2 id="mi-overview-title">平台简介</h2>

          <div className="mi-overview-copy mi-rise">
            <p className="mi-lead">
              面向校园、企业、社区
              <br />
              的心理筛查预警平台。
            </p>
            <p className="mi-lead">
              系统综合文字、语音与面部图像，结合相似案例与心理知识库生成筛查报告。
            </p>
          </div>

          <div className="mi-overview-figure">
            <section className="mi-panel mi-flow mi-rise" aria-labelledby="mi-flow-title">
              <h3 id="mi-flow-title">评估链路</h3>
              <ol className="mi-steps">
                <li>
                  <span className="mi-step-mark">
                    <ListPlus aria-hidden="true" />
                  </span>
                  <span>三模态采集</span>
                </li>
                <li>
                  <span className="mi-step-mark">
                    <Search aria-hidden="true" />
                  </span>
                  <span>哈希检索</span>
                </li>
                <li>
                  <span className="mi-step-mark">
                    <FileChartColumn aria-hidden="true" />
                  </span>
                  <span>RAG 报告</span>
                </li>
                <li>
                  <span className="mi-step-mark">
                    <BellRing aria-hidden="true" />
                  </span>
                  <span>分级预警</span>
                </li>
              </ol>
              <p className="mi-panel-note">高风险个案进入人工复核，处置过程可追溯。</p>
            </section>

            <section className="mi-panel mi-inputs mi-rise" aria-labelledby="mi-inputs-title">
              <h3 id="mi-inputs-title">三种采集方式</h3>
              <ul>
                <li>
                  <FilePenLine aria-hidden="true" />
                  <span>文字记录</span>
                </li>
                <li>
                  <Mic aria-hidden="true" />
                  <span>语音采样</span>
                </li>
                <li>
                  <ScanFace aria-hidden="true" />
                  <span>面部采集</span>
                </li>
              </ul>
            </section>
          </div>
        </section>

        {/* 二、核心技术 */}
        <section className="mi-chapter mi-technology" aria-labelledby="mi-tech-title">
          <p className="mi-kicker">{KICKERS[1]}</p>
          <h2 id="mi-tech-title">
            跨模态检索
            <br />
            与 RAG 生成
          </h2>

          <div className="mi-lead mi-tech-copy mi-rise">
            <p>系统对文字、语音与图像进行编码，通过动态跨模态哈希检索匹配相似案例。</p>
            <p>RAG 结合检索样例和专业知识库生成筛查报告，保留可追溯的依据。</p>
          </div>

          <section className="mi-panel mi-tech-figure" aria-labelledby="mi-tech-figure-title">
            <h3 id="mi-tech-figure-title">技术特点</h3>
            <ul className="mi-metrics">
              <li className="mi-rise">
                <strong>毫秒级</strong>
                <span>
                  相似案例
                  <br />
                  检索响应
                </span>
              </li>
              <li className="mi-rise">
                <strong>亿级</strong>
                <span>
                  汉明距离
                  <br />
                  检索规模
                </span>
              </li>
              <li className="mi-rise">
                <strong>双依据</strong>
                <span>
                  检索样例 +
                  <br />
                  专业知识库
                </span>
              </li>
            </ul>
            <ul className="mi-aside">
              <li>
                <Check aria-hidden="true" />
                <span>多哈希表增量更新，适应样本分布变化</span>
              </li>
              <li>
                <Check aria-hidden="true" />
                <span>查询自适应重排序，优化跨模态匹配</span>
              </li>
            </ul>
          </section>
        </section>

        {/* 三、状态评估 */}
        <section className="mi-chapter mi-assessment" aria-labelledby="mi-assessment-title">
          <p className="mi-kicker">{KICKERS[2]}</p>
          <h2 id="mi-assessment-title">
            三模态线索与
            <br />
            多维评估
          </h2>
          <p className="mi-lead mi-rise">
            系统把文本、音频与视觉线索放在同一时间轴上，帮助比较不同时段的状态变化。
          </p>

          <div className="mi-panel mi-assessment-card">
            <section className="mi-flow mi-rise" aria-labelledby="mi-channels-title">
              <h3 id="mi-channels-title">三模态线索</h3>
              <ul className="mi-channels">
                <li>
                  <FilePenLine aria-hidden="true" />
                  <span>文本</span>
                </li>
                <li>
                  <Mic aria-hidden="true" />
                  <span>音频</span>
                </li>
                <li>
                  <ScanFace aria-hidden="true" />
                  <span>视觉</span>
                </li>
              </ul>
            </section>

            <section className="mi-scales mi-rise" aria-labelledby="mi-scales-title">
              <h3 id="mi-scales-title">标准化量表</h3>
              <dl>
                <div>
                  <dt>PHQ-9</dt>
                  <dd>抑郁症状</dd>
                </div>
                <div>
                  <dt>GAD-7</dt>
                  <dd>焦虑症状</dd>
                </div>
                <div>
                  <dt>ISI</dt>
                  <dd>失眠程度</dd>
                </div>
                <div>
                  <dt>PSS-10</dt>
                  <dd>压力感受</dd>
                </div>
              </dl>
              <p>量表可单独填写，也可与三模态线索结合解读。</p>
            </section>
          </div>

          <ul className="mi-aside mi-aside-muted">
            <li>
              <ChartLine aria-hidden="true" />
              <span>回看压力水平、睡眠时长和情绪趋势</span>
            </li>
          </ul>
        </section>

        {/* 四、预警处置 */}
        <section className="mi-chapter mi-alert" aria-labelledby="mi-alert-title">
          <p className="mi-kicker">{KICKERS[3]}</p>
          <h2 id="mi-alert-title">四级预警与人工复核</h2>
          <p className="mi-lead mi-rise">
            多模态信号持续偏离个人基线时，系统按等级发出提醒。处置结论由专业人员确认。
          </p>

          <section className="mi-panel mi-alert-levels mi-rise" aria-labelledby="mi-levels-title">
            <h3 id="mi-levels-title">四级预警阈值</h3>
            <div className="mi-levels" aria-label="绿、黄、橙、红四级">
              <span data-level="green">状态平稳</span>
              <span data-level="yellow">建议留意</span>
              <span data-level="orange">需要关注</span>
              <span data-level="red">优先照顾</span>
            </div>
          </section>

          <ul className="mi-panel mi-checklist" aria-label="人工复核和处置要点">
            <li className="mi-rise">
              <Check aria-hidden="true" />
              <div>
                <h3>
                  <strong>
                    高风险个案 <b>100%</b> 进入人工复核队列
                  </strong>
                </h3>
                <p>系统自动转入，由咨询师复核，并可提供转介建议。</p>
              </div>
            </li>
            <li className="mi-rise">
              <Check aria-hidden="true" />
              <div>
                <h3>
                  <strong>处置全程留痕</strong>
                </h3>
                <p>自动预警 → 人工研判 → 个案跟踪 → 处置留痕</p>
              </div>
            </li>
          </ul>
        </section>

        {/* 五、隐私安全 */}
        <section className="mi-chapter mi-privacy" aria-labelledby="mi-privacy-title">
          <p className="mi-kicker">{KICKERS[4]}</p>
          <h2 id="mi-privacy-title">
            联邦学习与
            <br />
            「数据不出域」
          </h2>
          <p className="mi-lead mi-rise">
            跨机构协同训练时，原始心理数据留在各机构本地。机构之间只交换加密后的模型更新。
          </p>

          <section className="mi-panel mi-architecture mi-rise" aria-labelledby="mi-architecture-title">
            <h3 id="mi-architecture-title">联邦学习架构</h3>
            <table>
              <thead>
                <tr>
                  <th scope="col">环节</th>
                  <th scope="col">处理方式</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <th scope="row">学校 A、学校 B</th>
                  <td>各自在本地训练，原始数据留在本机构</td>
                </tr>
                <tr>
                  <th scope="row">跨机构交换</th>
                  <td>仅传输加密后的模型更新</td>
                </tr>
                <tr>
                  <th scope="row">全局模型</th>
                  <td>汇总各机构的模型更新</td>
                </tr>
              </tbody>
            </table>
            <ul className="mi-aside">
              <li>
                <Check aria-hidden="true" />
                <span>横向联邦用于同类机构协同建模</span>
              </li>
              <li>
                <Check aria-hidden="true" />
                <span>纵向联邦用于联合同一人群的多源特征</span>
              </li>
              <li>
                <Check aria-hidden="true" />
                <span>联邦迁移让小样本机构也能参与</span>
              </li>
            </ul>
          </section>
        </section>
      </div>

      <footer className="mi-footer">
        <button
          type="button"
          className="mi-chapter-link"
          data-back={isLast ? '' : undefined}
          onClick={() => goToChapter(targetIndex)}
        >
          <span>{CHAPTER_NAMES[targetIndex]}</span>
          <ChevronDown aria-hidden="true" />
          <span className="sr-only">{isLast ? '返回上一章' : '前往下一章'}</span>
        </button>
      </footer>
    </div>
  );
}
