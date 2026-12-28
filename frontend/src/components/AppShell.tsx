import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import type { ComponentType } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation, useNavigate } from "react-router-dom";
import RetainedWorkspace from './RetainedWorkspace';
import { useTheme } from '../hooks/useTheme';
import { PageActionsContext, usePageActive } from '../services/pageActivity';
import {
  ArrowUpRight,
  NotebookPen,
  BrainCircuit,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Database,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageCircle,
  Moon,
  Network,
  ListChecks,
  Search,
  Settings,
  FileLock2,
  ShieldCheck,
  Sun,
  TriangleAlert,
  UserRound,

} from "lucide-react";
import { getCurrentSession, logout } from "../auth/session";
import { prefetchPage, workspacePrefetchOrder } from "../routes/pageModules";
import { getMyAccount } from "../services/mockApi";
import Aurora from "./Aurora";
import BrandLogo from "./BrandLogo";
import BackToTop from './BackToTop';
import NotificationBell from './NotificationBell';

/* 前后盖分离的文件夹图标：背板静止，前盖 .folder-flap 可独立做开合动画 */
function FolderToggleIcon({ className, strokeWidth = 1.7 }: { className?: string; strokeWidth?: number }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`nav-folder-icon ${className ?? ""}`}
      aria-hidden="true"
    >
      <path className="folder-state-closed" d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" />
      <path className="folder-state-open" d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2" />
    </svg>
  );
}

interface NavigationItem {
  path: string;
  label: string;
  description: string;
  icon: ComponentType<{ className?: string; strokeWidth?: number }>;
  group: string;
}

const mobileQuery = "(max-width: 1023px)";
const subscribeToViewport = (callback: () => void) => {
  const media = window.matchMedia(mobileQuery);
  media.addEventListener("change", callback);
  return () => media.removeEventListener("change", callback);
};
const getMobileSnapshot = () => window.matchMedia(mobileQuery).matches;

/* 预取统一走 routes/pageModules.ts 的 prefetchPage：
   - 后台静默队列在首屏忙完后逐个预取当前角色的全部工作区页面；
   - 侧栏悬停/聚焦立即插队预取，已下载的自动跳过。
   只下代码，不调接口、不渲染页面。 */

/* ── 顶栏下拉的锚定定位（portal 渲染） ───────────────────────────────────────
   顶栏 .nav-blur 上有 mask-image（毛玻璃底部渐隐），mask 作用于整个子树，
   留在顶栏里的下拉会被裁得看不见也点不到（2026-10-14 实测）。
   因此下拉统一用 createPortal 挂到 document.body，按触发元素的实时位置定位。
   顶栏是 sticky 的，滚动 / 缩放时触发元素位置会变，这里持续重算，
   下拉 therefore 始终贴在按钮下方。 */
function useAnchorRect(
  open: boolean,
  anchorRef: React.RefObject<HTMLElement | null>,
) {
  const [rect, setRect] = useState<DOMRect | null>(null);
  useLayoutEffect(() => {
    /* 关闭时不清空 rect：渲染本就受 open 门控，旧位置不会被看到；
       重开时 compute() 会在同一帧内刷新，避免 effect 内直接 setState。 */
    if (!open) return;
    const compute = () => {
      const el = anchorRef.current;
      if (el) setRect(el.getBoundingClientRect());
    };
    compute();
    /* capture: true —— 页面在任何容器里滚动都要能听到 */
    window.addEventListener("scroll", compute, true);
    window.addEventListener("resize", compute);
    return () => {
      window.removeEventListener("scroll", compute, true);
      window.removeEventListener("resize", compute);
    };
  }, [open, anchorRef]);
  return rect;
}

export default function AppShell({ mode }: { mode: "admin" | "personal" }) {
  const pageActive = usePageActive();
  const location = useLocation();
  const navigate = useNavigate();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const isMobile = useSyncExternalStore(
    subscribeToViewport,
    getMobileSnapshot,
    () => false,
  );
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [profileOpen, setProfileOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const profileRef = useRef<HTMLDivElement>(null);
  const searchContainerRef = useRef<HTMLDivElement>(null);
  /* portal 下拉的容器引用：脱离顶栏 DOM 后，"点外面关闭"仍要认得它们 */
  const menuRef = useRef<HTMLDivElement>(null);
  const searchResultsRef = useRef<HTMLDivElement>(null);
  const menuRect = useAnchorRect(profileOpen && pageActive, profileRef);
  const searchRect = useAnchorRect(searchOpen && pageActive, searchContainerRef);
  const { theme, toggleTheme } = useTheme();
  const [avatar, setAvatar] = useState("");
  /* 头像只在设置页修改；这里取一次并监听设置页发出的更新事件，
     避免每次切换页面都重新请求账号信息。 */
  useEffect(() => {
    let alive = true;
    getMyAccount()
      .then((acc) => { if (alive) setAvatar(acc?.avatar || ""); })
      .catch(() => {});
    const onAvatar = (event: Event) => {
      const detail = (event as CustomEvent<string>).detail;
      setAvatar(typeof detail === "string" ? detail : "");
    };
    window.addEventListener("account-avatar-updated", onAvatar);
    return () => {
      alive = false;
      window.removeEventListener("account-avatar-updated", onAvatar);
    };
  }, []);
  const isDark = theme === "dark";
  const isAdmin = mode === "admin";
  const username =
    getCurrentSession()?.username || (isAdmin ? "管理员" : "个人用户");
  const root = `/${mode}`;
  /* 后台静默预取：首屏忙完后，利用浏览器空闲时间逐个把当前角色的工作区页面 chunk 下好。
     每次只下一个，下完再等下一次空闲，不和当前页面抢带宽；鼠标悬停/聚焦侧栏时立即插队，
     已预取过的自动跳过（pageModules 里按路径去重）。只下代码，不调接口、不渲染页面。 */
  useEffect(() => {
    let cancelled = false;
    let idleId: number | undefined;
    let timer: number | undefined;
    const idle = window as Window & {
      requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    const schedule = (fn: () => void) => {
      if (typeof idle.requestIdleCallback === "function") {
        idleId = idle.requestIdleCallback(fn, { timeout: 2000 });
      } else {
        timer = window.setTimeout(fn, 600);
      }
    };

    const queue = [...workspacePrefetchOrder[isAdmin ? "admin" : "personal"]];
    const step = () => {
      if (cancelled) return;
      const next = queue.shift();
      if (!next) return;
      void prefetchPage(next).then(() => {
        if (!cancelled) schedule(step);
      });
    };
    schedule(step);

    return () => {
      cancelled = true;
      if (idleId !== undefined) idle.cancelIdleCallback?.(idleId);
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [isAdmin]);
  const chatPage = location.pathname.replace(/\/$/, '') === `${root}/me/chat`;
  const [pageActionsSlot, setPageActionsSlot] = useState<HTMLDivElement | null>(null);
  const items: NavigationItem[] = [
    {
      path: `${root}/dashboard`,
      label: isAdmin ? "数据概览" : "个人首页",
      description: isAdmin
        ? "筛查、预警与处置情况，一目了然。"
        : "关注每一天的状态，记录属于您的积极变化。",
      icon: LayoutDashboard,
      group: "工作空间",
    },
    /* 个人端把「心理筛查」与「多模态采集」合成一页：文本 / 语音 / 图像 /
       量表四个标签页都在 /personal/screening，侧栏因此只留一项，
       图标沿用原本「心理筛查」那张清单。
       管理端的「多模态采集」是另一件事（全量采集数据看板），仍然独立成项。 */
    {
      path: `${root}/screening`,
      /* 个人端改叫「心理筛查分析」并归到「智能分析」：
         这一页现在一半是记录、一半是检索分析，重心在"分析"这一侧，
         和「筛查记录」（只管回看）分开放更好找。
         管理端语义没变，仍在「工作空间」里叫「筛查管理」。 */
      label: isAdmin ? "筛查管理" : "心理筛查分析",
      description: isAdmin
        ? "管理筛查记录，及时了解心理健康状态。"
        : "做量表、记录近况，并比对相似样本、查看分析结论。",
      icon: ClipboardList,
      group: isAdmin ? "工作空间" : "智能分析",
    },
    ...(isAdmin
      ? [
          {
            path: `${root}/data-collection`,
            label: "多模态采集",
            description: "通过文字、语音与图像，记录更完整的状态。",
            icon: Database,
            group: "工作空间",
          },
          {
            path: `${root}/review`,
            label: "数据审核",
            description: "新数据进公共池与训练池前的人工把关。",
            icon: ShieldCheck,
            group: "工作空间",
          },
          {
            path: `${root}/cases`,
            label: "案例管理",
            description: "汇集案例资料，持续跟踪干预与恢复进展。",
            icon: FolderToggleIcon,
            group: "工作空间",
          },
        ]
      : []),
    /* 「智能心理助手」三件套**只属于个人端**：
       它们是"我的"视角（陪伴我 / 我的图谱 / 推给我），路径也只在
       /personal 下注册过路由。之前这三条没做侧栏过滤，管理端也会渲染出来，
       指向 /admin/me/* —— 全是坏链接。
       管理端对应的是另外三件事（AI 辅助研判 / 个案关系图谱 / 干预方案与推送管理），
       属于"研判 + 处置 + 留痕"，等实现后再挂到管理端的「智能研判」分组下。 */
    ...(isAdmin
      ? []
      : [
          {
            path: `${root}/me/chat`,
            label: "AI 陪伴对话",
            description: "随时说说此刻的感受，获得陪伴与回应。",
            icon: MessageCircle,
            group: "智能心理助手",
          },
          {
            path: `${root}/me/kg`,
            label: "我的心理档案",
            description: "了解近期状态，查看并纠正管家记忆和知识图谱。",
            icon: Network,
            group: "智能心理助手",
          },
          {
            path: `${root}/me/feed`,
            label: "建议与行动",
            description: "把适合您的建议化为小计划，记录效果并持续调整。",
            icon: ListChecks,
            group: "智能心理助手",
          },
        ]),
      /* 个人端的「检索与分析」已合并进「心理筛查分析」的检索标签页，
         这里换成「筛查记录」——把提交过的记录与当时结论按时间沉淀下来。
         管理端语义不同（跨个案查找证据），仍保留独立检索入口。 */
    ...(isAdmin
      ? [
          {
            path: `${root}/retrieval`,
            label: "检索与分析",
            description: "查找相似案例，获取有据可循的分析与建议。",
            icon: Search,
            group: "智能分析",
          },
        ]
      : [
          {
            path: `${root}/records`,
            label: "筛查记录",
            /* 放进「工作空间」：这一页是"我提交过什么、当时判成什么样"，
               和「心理筛查分析」（新做一次记录/检索）分开放更好找。 */
            description: "量表、文字、语音与图像筛查，按时间统一回看。",
            icon: NotebookPen,
            group: "工作空间",
          },
        ]),
    ...(isAdmin
      ? [
          {
            path: `${root}/agent-workbench`,
            label: "预警研判与处置",
            description: "查看预警和群体筛查，核对个案证据，分配并跟进随访。",
            icon: BrainCircuit,
            group: "智能分析",
          },
        ]
      : []),
    ...(!isAdmin ? [{
      path: `${root}/alerts`,
      label: "预警中心",
      description: "查看风险变化，跟进每一条需要关注的提醒。",
      icon: TriangleAlert,
      group: "健康管理",
    }] : []),
    /* 用户端保留「个人资料」（原「我的档案」）——
       那是筛查记录的入口，首次引导落库后要靠它回看。 */
    ...(isAdmin
      ? []
      : [
          {
            path: `${root}/cases`,
            label: "个人资料",
            description: "把筛查、采集和行动记录，整理成您的健康档案。",
            icon: FolderToggleIcon,
            group: "健康管理",
          },
        ]),
  ];
  const active =
    items.find(
      (item) =>
        location.pathname === item.path ||
        location.pathname.startsWith(`${item.path}/`),
    ) || items[0];
  const isDashboard =
    location.pathname === `${root}/dashboard` ||
    /* 首页的另一版（对照用），同样自带 hero */
    location.pathname === `${root}/dashboard-alt`;
  /* 个人端首页自带整块 hero（眉标 + 场景标题 + 一句话），
     外壳这一层如果照旧渲染「个人端 · 工作空间 / 个人首页 / …」，
     页名就会在一屏里出现两遍 —— 这正是评审提过的重复。
     管理端首页没做改造，所以只管个人端。 */
  /* 知识图谱页同理：它自带标题卡（「我的个人知识图谱」+ 连接状态 + 刷新），
     外壳再渲染一次「我的知识图谱 / 把记录里的线索连成图…」既是同一句话
     说两遍，又白占约 120px —— 而这一页要在一屏里放下整张星图（见 index.css
     的 .kg-fullheight 高度链）。让位之后，内容区高度 = 视口 − 顶栏 − 24px，
     星图作为该页唯一可伸缩的一块吃掉剩余高度。 */
  const hasOwnHero = (isDashboard && !isAdmin) || location.pathname === `${root}/me/kg`;
  const breadcrumb = !isDashboard && (
    <nav aria-label="面包屑" className="flex items-center gap-2 pt-1 text-sm">
      <Link to={`${root}/dashboard`} className="text-slate-500 transition-colors hover:text-primary-600">
        {isAdmin ? "管理首页" : "个人首页"}
      </Link>
      <ChevronRight className="h-4 w-4 text-slate-400" />
      <span className="text-slate-700">{active.label}</span>
    </nav>
  );
  const results = items.filter((item) =>
    `${item.label}${item.description}`.includes(query.trim()),
  );

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [location.pathname]);

  useEffect(() => {
    if (!isMobile || !mobileOpen || !pageActive) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [isMobile, mobileOpen, pageActive]);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (!pageActive) return;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchRef.current?.focus();
        setSearchOpen(true);
      }
      if (event.key === "Escape") {
        setSearchOpen(false);
        setProfileOpen(false);
        setMobileOpen(false);
      }
    };
    const handleOutside = (event: PointerEvent) => {
      const target = event.target as Node;
      /* 下拉已 portal 到 body，判断"点外面"时要把下拉自身也算作内域 */
      if (
        !profileRef.current?.contains(target) &&
        !menuRef.current?.contains(target)
      )
        setProfileOpen(false);
      if (
        !searchContainerRef.current?.contains(target) &&
        !searchResultsRef.current?.contains(target)
      )
        setSearchOpen(false);
    };
    window.addEventListener("keydown", handleKey);
    window.addEventListener("pointerdown", handleOutside);
    return () => {
      window.removeEventListener("keydown", handleKey);
      window.removeEventListener("pointerdown", handleOutside);
    };
  }, [pageActive]);

  const closeNavigation = () => {
    setMobileOpen(false);
    setSearchOpen(false);
    setQuery("");
    setProfileOpen(false);
  };
  const handleLogout = async () => {
    setSigningOut(true);
    try {
      await logout();
    } finally {
      navigate("/auth", { replace: true });
    }
  };
  return (
    <div
      className="app-shell min-h-screen bg-page text-slate-800"
      data-collapsed={collapsed}
      data-mobile-open={mobileOpen}
    >
      {/* 环境光背景：与主页内容屏同一层极光，固定铺在整个工作台之下。
          侧栏与顶栏都是毛玻璃，光斑会从玻璃后面透出来——这正是登录页/主页
          「同一张背景、模糊度不同」的分层方式。 */}
      <div className="app-ambient">
        <Aurora />
        {/* 与登录页同一层细网格纹理，压在极光之上，往下淡出 */}
        <div className="app-grid" />
      </div>
      <a
        href="#main-content"
        className="sr-only fixed left-4 top-4 z-[60] rounded-lg bg-primary-500 p-3 text-white focus:not-sr-only"
        onClick={(event) => {
          event.preventDefault();
          document.getElementById("main-content")?.focus();
        }}
      >
        跳转到主要内容
      </a>
      {mobileOpen && (
        <button
          className="fixed inset-0 z-30 bg-slate-900/35 backdrop-blur-sm lg:hidden"
          aria-label="关闭导航遮罩"
          onClick={() => setMobileOpen(false)}
        />
      )}
      {/* 只有导航区（.sidebar-nav）滚动：底部说明卡与页脚留在文档流里，
          短窗口下不会再被吸底的页脚盖住。 */}
      <aside
        className="app-sidebar"
        aria-label={isAdmin ? "管理端导航" : "个人端导航"}
        inert={isMobile && !mobileOpen}
      >
        {/* 品牌行高度与顶栏一致（都是 64px）：侧栏与顶栏的底边因此落在同一条
            水平线上，不再出现"侧栏头比顶栏高一截"的错位。 */}
        <div className="flex h-16 shrink-0 items-center justify-between px-5">
          <Link
            to={`${root}/dashboard`}
            onClick={closeNavigation}
            aria-label="系统首页"
          >
            <BrandLogo />
          </Link>
          <button
            className="text-slate-400 lg:hidden"
            aria-label="收起侧栏"
            onClick={() => setMobileOpen(false)}
          >
            <ChevronLeft className="h-5 w-5" />
          </button>
        </div>
        <nav className="sidebar-nav app-scrollbar px-5 pb-5">
          {["工作空间", "智能分析", "智能心理助手", "健康管理"]
            .filter((group) => items.some((item) => item.group === group))
            .map((group) => (
            <div className="sidebar-group mb-7" key={group}>
              <div className="sidebar-group-title mb-3 flex h-5 items-center px-3 text-[12px] font-medium tracking-widest text-slate-400">
                <span className="sidebar-label">{group}</span>
              </div>
              <div className="space-y-1.5">
                {items
                  .filter((item) => item.group === group)
                  .map((item) => (
                    <Link
                      key={item.path}
                      to={item.path}
                      onClick={closeNavigation}
                      onMouseEnter={() => prefetchPage(item.path)}
                      onFocus={() => prefetchPage(item.path)}
                      className="sidebar-link"
                      aria-current={
                        active.path === item.path ? "page" : undefined
                      }
                      title={item.label}
                    >
                      <item.icon
                        className="h-5 w-5 shrink-0"
                        strokeWidth={1.7}
                      />
                      <span className="sidebar-label flex-1">{item.label}</span>
                      {active.path === item.path && (
                        <ChevronRight className="sidebar-label h-4 w-4 shrink-0" />
                      )}
                    </Link>
                  ))}
              </div>
            </div>
          ))}
        </nav>
        {/* 评审意见第 4 条：这张「每一份关注，都有意义」的卡片视觉上像功能入口，
            实际只展示说明文字 —— 直接移除，底部只保留一行低对比度的空间名称。 */}
        <div className="sidebar-footer">
          <span className="sidebar-label">
            心理健康 · {isAdmin ? "管理工作空间" : "个人健康空间"}
          </span>
        </div>
      </aside>
      <button
        type="button"
        className="sidebar-handle"
        aria-label={collapsed ? "展开侧栏" : "折叠侧栏"}
        aria-expanded={!collapsed}
        title={collapsed ? "展开侧栏" : "折叠侧栏"}
        onClick={() => setCollapsed(!collapsed)}
      >
        {collapsed ? (
          <ChevronRight className="h-[18px] w-[18px]" strokeWidth={1.7} />
        ) : (
          <ChevronLeft className="h-[18px] w-[18px]" strokeWidth={1.7} />
        )}
      </button>
      <div className="app-frame" inert={isMobile && mobileOpen}>
        {/* 顶栏：与登录页/主页同一套做法——不再有自己的底色，只做毛玻璃，
            高度同为 64px。原先的"白底 + 下边框"会横出一条色带，
            与页面底色割裂，正是登录页那版刻意去掉的做法。 */}
        <header className="nav-blur sticky top-0 z-20 flex h-16 items-center gap-3 px-4 sm:px-7">
          <div className="flex shrink-0 items-center gap-3">
            <button
              className="ui-icon-button lg:hidden"
              aria-label="打开导航"
              aria-expanded={mobileOpen}
              onClick={() => setMobileOpen(!mobileOpen)}
            >
              <Menu className="h-5 w-5" />
            </button>
            {/* 品牌 ｜ 当前页名：与登录页/主页顶栏同一做法，让人一眼知道在哪一页。
                whitespace-nowrap 必须加，否则窄屏下 flex 会把中文逐字换行。 */}
            <span className="hidden whitespace-nowrap text-[15px] font-medium text-primary-600 sm:inline">
              {isAdmin ? "管理端" : "个人端"}
            </span>
            <span
              aria-hidden="true"
              className="hidden h-5 w-px bg-slate-300/80 sm:block"
            />
            {/* 顶栏第二段显示**分组名**（工作空间 / 智能分析 / 健康管理…），
                不是页名。页名下面的大标题已经写了，顶栏再说一遍是重复；
                而分组名放在这里，正好承担"我在哪一块"这个定位，
                页头那行眉标因此可以去掉（见下方 hasOwnHero 附近的说明）。 */}
            <span className="hidden whitespace-nowrap text-[15px] font-medium text-slate-700 sm:inline">
              {active.group}
            </span>
          </div>
          <NotificationBell />
          {/* 页面搜索：手机上整块隐藏。
              窄屏里它被夹在「铃铛 / 头像 / 主题」之间，宽度只剩一百来像素，
              输入框和右侧控件在灵动岛两侧互相挤压；桌面上仍然完整可用。
              移动端找页面改走抽屉里的导航（分组 + 页面名已经足够）。 */}
          <div className="absolute left-1/2 hidden w-80 -translate-x-1/2 lg:block">
            <div className="relative w-full" ref={searchContainerRef}>
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" />
              <input
                ref={searchRef}
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setSearchOpen(true);
                }}
                onFocus={() => setSearchOpen(true)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && results[0]) {
                    navigate(results[0].path);
                    closeNavigation();
                  }
                }}
                aria-label="搜索页面"
                aria-expanded={searchOpen}
                aria-controls="page-search-results"
                placeholder="搜索页面…"
                className="ui-search-input h-10 w-full rounded-xl border border-slate-200/80 bg-white/70 pl-10 pr-3 text-sm backdrop-blur transition-colors hover:border-slate-300 sm:pr-16"
              />
              <kbd className="kbd-cap pointer-events-none absolute right-2.5 top-2.5 hidden rounded border border-slate-200/80 bg-white/60 px-1.5 py-0.5 text-[12px] text-slate-400 sm:block">
                ⌘ K
              </kbd>
              {/* 搜索结果下拉：portal 到 body 定位。
                  留在顶栏内会被 .nav-blur 的 mask 渐隐整块裁掉（2026-10-14 实测）。 */}
              {searchOpen && pageActive &&
                searchRect &&
                createPortal(
                  <div
                    id="page-search-results"
                    ref={searchResultsRef}
                    className="ui-popover fixed z-[100] overflow-hidden rounded-2xl border border-slate-200 bg-white p-2 shadow-[0_24px_70px_-36px_rgba(16,24,40,0.35)]"
                    style={{
                      top: searchRect.bottom + 8,
                      left: searchRect.left,
                      width: searchRect.width,
                    }}
                  >
                    <p className="px-3 py-2 text-xs text-slate-400">快速前往</p>
                    {results.length ? (
                      results.map((item) => (
                        <Link
                          className="flex items-center gap-3 rounded-xl px-3 py-3 text-sm text-slate-600 hover:bg-primary-50 hover:text-primary-600"
                          key={item.path}
                          to={item.path}
                          onClick={closeNavigation}
                        >
                          <item.icon className="h-4 w-4" />
                          {item.label}
                          <ArrowUpRight className="ml-auto h-3.5 w-3.5" />
                        </Link>
                      ))
                    ) : (
                      <p className="px-3 py-4 text-sm text-slate-500">
                        没有找到相关页面
                      </p>
                    )}
                  </div>,
                  document.body,
                )}
            </div>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-1.5 sm:gap-2.5">
            <div className="relative" ref={profileRef}>
              <button
                onClick={() => setProfileOpen(!profileOpen)}
                aria-label="用户菜单"
                aria-expanded={profileOpen}
                className="user-menu-btn flex items-center gap-2.5 rounded-full py-1 pl-1 pr-1.5 transition-colors duration-200 hover:bg-white/70 sm:pr-2.5"
              >
                <span className="user-avatar-ring flex h-9 w-9 items-center justify-center overflow-hidden rounded-full bg-primary-50 text-sm font-semibold text-primary-600">
                  {avatar ? (
                    <img src={avatar} alt="头像" className="h-full w-full object-cover" />
                  ) : (
                    username.slice(0, 1).toUpperCase()
                  )}
                </span>
                <span className="hidden text-left sm:block">
                  <span className="block max-w-28 truncate text-sm font-medium text-slate-700">
                    {username}
                  </span>
                  <span className="block text-[12px] text-slate-400">
                    {isAdmin ? "管理员" : "个人用户"}
                  </span>
                </span>
                <ChevronDown className="hidden h-4 w-4 text-slate-400 sm:block" />
              </button>
              {/* 用户菜单（退出登录在这里）：同样 portal 到 body，逃离顶栏 mask */}
              {profileOpen && pageActive &&
                menuRect &&
                createPortal(
                  <div
                    ref={menuRef}
                    className="ui-popover fixed z-[100] w-56 rounded-2xl border border-slate-200 bg-white p-3 shadow-[0_24px_70px_-36px_rgba(16,24,40,0.35)]"
                    style={{
                      top: menuRect.bottom + 12,
                      left: Math.max(8, menuRect.right - 224),
                    }}
                  >
                    <div className="border-b border-slate-100 px-2 pb-3">
                      <p className="truncate text-sm font-semibold text-slate-800">
                        {username}
                      </p>
                      <p className="mt-1 text-xs text-slate-400">
                        {isAdmin ? "管理工作空间" : "个人健康空间"}
                      </p>
                    </div>
                    {/* 管理端的「案例管理」已挪到侧栏「工作空间」分组，
                        这里只保留用户端的「我的档案」。 */}
                    {!isAdmin && (
                      <Link
                        to={`${root}/cases`}
                        onClick={closeNavigation}
                        className="mt-2 flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm text-slate-600 transition-colors hover:bg-slate-50"
                      >
                        <UserRound className="h-4 w-4" />
                        个人资料
                      </Link>
                    )}
                    {/* 账号设置：跳转到整页 /personal/settings 或 /admin/settings。
                        不在这里做浮窗 —— 改密码要三个输入框，浮窗局促，点外面就没了。 */}
                    <Link
                      to={`${root}/settings`}
                      onClick={closeNavigation}
                      className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm text-slate-600 transition-colors hover:bg-slate-50"
                    >
                      <Settings className="h-4 w-4" />
                      账号设置
                    </Link>
                    {/* 隐私政策：从侧栏页脚挪到本人的头像菜单里，和账号设置放一起 */}
                    <Link
                      to="/privacy"
                      onClick={closeNavigation}
                      className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm text-slate-600 transition-colors hover:bg-slate-50"
                    >
                      <FileLock2 className="h-4 w-4" />
                      隐私政策
                    </Link>
                    <button
                      disabled={signingOut}
                      onClick={handleLogout}
                      className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm text-slate-600 transition-colors hover:bg-slate-50 disabled:opacity-50"
                    >
                      <LogOut className="h-4 w-4" />
                      {signingOut ? "正在退出…" : "退出登录"}
                    </button>
                  </div>,
                  document.body,
                )}
            </div>
            {/* 深浅色切换：与登录页/主页顶栏同一个按钮（无底框、36px 圆角方块、
                图标 hover 旋转），三处顶栏因此完全一致。 */}
            <button
              type="button"
              onClick={toggleTheme}
              aria-pressed={isDark}
              aria-label={isDark ? "切换为浅色模式" : "切换为深色模式"}
              title={isDark ? "切换为浅色模式" : "切换为深色模式"}
              className="ui-icon-button group grid h-9 w-9 shrink-0 place-items-center rounded-lg text-slate-500 transition-all duration-200 hover:bg-white/80 hover:text-primary-700 active:scale-90 active:bg-white"
            >
              <span className="transition-transform duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] group-hover:rotate-[120deg] group-active:rotate-180">
                {isDark ? (
                  <Sun className="h-5 w-5" />
                ) : (
                  <Moon className="h-5 w-5" />
                )}
              </span>
            </button>
          </div>
        </header>
        <main className="app-content" id="main-content" tabIndex={-1}>
          {/* 页面头：与登录页卡片同一套层级——眉标（13px / 字距 .16em / 主色）
              + 标题 + 说明。原先只有 h1 + 说明，看起来是"后台模板"，
              加上眉标后两端页面与登录页的阅读节奏一致了。
              个人端首页自带 hero，这里整块让位（见 hasOwnHero）。 */}
          {!hasOwnHero && (
          <div className="mb-7">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <h1 className="app-page-title text-slate-900">
                  {active.label}
                </h1>
                <p className="mt-2.5 max-w-[760px] text-[15px] leading-7 text-slate-600">
                  {active.description}
                </p>
              </div>
              {/* 面包屑只在二级页出现。首页上「个人首页 > 个人首页」是同一句话
                  说两遍，标题区已经有了，这里就不必再重复一遍。 */}
              {chatPage ? (
                <div className="chat-page-header-right">
                  {breadcrumb}
                  <div ref={setPageActionsSlot} className="chat-page-actions-slot" />
                </div>
              ) : breadcrumb}
            </div>
          </div>
          )}
          {/* 工作页由 RetainedWorkspace 保留；外壳不能随路径变化重新挂载。 */}
          {/* 管理端所有页面 + 个人端首页显示回到顶部（个人端其余页面内容短，不需要） */}
          {(isAdmin || isDashboard) && <BackToTop />}
          <div className="page-body">
            <PageActionsContext.Provider value={chatPage ? pageActionsSlot : null}>
              <RetainedWorkspace key={`${mode}:${getCurrentSession()?.username ?? ''}`} />
            </PageActionsContext.Provider>
          </div>
          
        </main>
      </div>
    </div>
  );
}
