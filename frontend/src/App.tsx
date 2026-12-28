import { Routes, Route, Navigate, useSearchParams } from 'react-router-dom';
import { lazy, Suspense, type ReactElement } from 'react';
import RetainedWorkspace from './components/RetainedWorkspace';
import ScrollToTop from './components/ScrollToTop';
import ScrollHint from './components/ScrollHint';

import ConsentHost from './components/ConsentHost';
import LandingPage from './pages/LandingPage';
import MobileHome from './mobile/MobileHome';
import { useClientMode } from './mobile/clientMode';
import LoginPage from './pages/LoginPage';
import { getCurrentSession } from './auth/session';

// Defer workspaces and charts until their route is visited.
const Layout = lazy(() => import('./components/Layout'));
const Dashboard = lazy(() => import('./pages/Dashboard'));
const DataCollection = lazy(() => import('./pages/DataCollection'));
const ScreeningRecords = lazy(() => import('./pages/ScreeningRecords'));
const AccountSettings = lazy(() => import('./pages/AccountSettings'));
const PrivacyPolicy = lazy(() => import('./pages/PrivacyPolicy'));
const Alerts = lazy(() => import('./pages/Alerts'));
const Cases = lazy(() => import('./pages/Cases'));
const SystemSelector = lazy(() => import('./pages/SystemSelector'));
const AdminLayout = lazy(() => import('./admin/components/AdminLayout'));
const AdminDashboard = lazy(() => import('./admin/pages/AdminDashboard'));
const AdminScreening = lazy(() => import('./admin/pages/AdminScreening'));
const AdminDataCollection = lazy(() => import('./admin/pages/AdminDataCollection'));
const AdminReview = lazy(() => import('./admin/pages/AdminReview'));
const AdminRetrieval = lazy(() => import('./admin/pages/AdminRetrieval'));
const AdminCases = lazy(() => import('./admin/pages/AdminCases'));
const AdminAgentWorkspace = lazy(() => import('./admin/pages/AgentWorkspaceV2'));
const MobileIntroPage = lazy(() => import('./mobile/MobileIntroPage'));
const WelcomePage = lazy(() => import('./pages/WelcomePage'));
const FirstRunQuestionnaire = lazy(() => import('./pages/first/FirstRunQuestionnaire'));
const FirstRunSupplement = lazy(() => import('./pages/first/FirstRunSupplement'));
const FirstRunResult = lazy(() => import('./pages/first/FirstRunResult'));
const ChatPage = lazy(() => import('./pages/me/ChatPage'));
const KgPage = lazy(() => import('./pages/me/KgPage'));
const ProfilePage = lazy(() => import('./pages/me/ProfilePage'));
const FeedPage = lazy(() => import('./pages/me/FeedPage'));
const ActionsPage = lazy(() => import('./pages/me/ActionsPage'));

function RequireRole({ role, children }: { role: 'admin' | 'user'; children: ReactElement }) {
  const session = getCurrentSession();
  if (!session) {
    return <Navigate to="/auth" replace />;
  }

  if (session.role !== role) {
    return <Navigate to={session.role === 'admin' ? '/admin/dashboard' : '/personal/dashboard'} replace />;
  }

  return children;
}

function SessionWorkspaces() {
  const session = getCurrentSession();
  if (!session) return <Navigate to="/auth" replace />;
  return <RetainedWorkspace key={`${session.role}:${session.username}`} groupShells />;
}

/** 按需加载的占位：给一块与页面同色的骨架，避免切换时闪白 */
function RouteFallback() {
  return (
    <div className="grid min-h-[60vh] place-items-center bg-page">
      <div className="flex items-center gap-2 text-sm text-slate-400">
        <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-slate-300 border-t-transparent" />
        正在打开…
      </div>
    </div>
  );
}

/**
 * 旧地址 /personal/retrieval → 新的 /personal/screening?tab=retrieval
 *
 * 为什么不用普通的 <Navigate to="...">：
 * 旧链接常带查询参数（?q=<那条输入>、?assessmentSupplementId=<id>、?screeningId=），
 * 直接被重定向到不带参数的地址会把它们全丢掉，点进来就只剩一张空检索页。
 * 这里先原样搬过去再补一个 tab=retrieval。
 */
function LegacyRetrievalRedirect() {
  const [params] = useSearchParams();
  const next = new URLSearchParams(params);
  next.set('tab', 'retrieval');
  return <Navigate to={`/personal/screening?${next.toString()}`} replace />;
}

function LegacyAdminAlertRedirect() {
  const [params] = useSearchParams();
  const next = new URLSearchParams(params);
  next.set('tab', 'alerts');
  next.set('scope', 'live');
  return <Navigate to={`/admin/agent-workbench?${next.toString()}`} replace />;
}

export default function App() {
  /* 登录前的宣传页按客户端分派：手机走一屏首页 + 独立五章介绍，
     桌面仍用原来的长页 LandingPage。判定只在加载时做一次（见 clientMode.ts），
     所以拖动窗口或横竖屏切换不会把正在读的页面换成另一套布局。 */
  const clientMode = useClientMode();

  return (
    <Suspense fallback={<RouteFallback />}>
    {/* 路由切换即滚回顶部：单页应用不会自动复位滚动位置，
        否则从翻到中间的页面点进登录/首次引导/量表页，会停在上一页的高度上。
        放在 Suspense 内、Routes 之前，保证每次路径变化都执行。 */}
    <ConsentHost />
    <ScrollToTop />
    {/* 「下面还有内容」的底部提醒，仅手机端显示；滚到底自动消失 */}
    <ScrollHint />
    <Routes>
      <Route
        path="/"
        element={clientMode === 'mobile' ? <MobileHome /> : <LandingPage />}
      />
      {/* 「了解平台」五章：只有手机端有独立页面；桌面把 /intro 收回主页长页 */}
      <Route
        path="/intro"
        element={clientMode === 'mobile' ? <MobileIntroPage /> : <Navigate to="/" replace />}
      />
      <Route path="/login" element={<LoginPage />} />
      {/* 旧地址兼容：原 /auth 是「介绍 + 登录」合页，现统一到登录页 */}
      <Route path="/auth" element={<Navigate to="/login" replace />} />
      <Route path="/selector" element={<SystemSelector />} />
      {/* 隐私政策放在角色守卫之外：个人端与管理端都能从侧栏页脚进来看，
          不会被各自的 RequireRole 拦住 */}
      <Route path="/privacy" element={<PrivacyPolicy />} />
      <Route element={<SessionWorkspaces />}>

      {/* 个人端首次登录的欢迎页：独立成页（不带侧栏，与登录页同一套顶栏）。
          只在账号第一次登录时由登录页跳进来；主页空状态的入口也会走到这里，
          所以它本身不做"是不是首次"的判断，随时可以当"选量表"页用。 */}
      <Route
        path="/personal/welcome"
        element={
          <RequireRole role="user">
            <WelcomePage />
          </RequireRole>
        }
      />

      {/* 首次引导的三步向导：01 逐题作答 → 02 补充记录（可选）→ 03 本次结果。
          同样是独立成页（与欢迎页共用外壳），不走工作台的侧栏布局。 */}
      <Route
        path="/personal/first/questionnaire"
        element={
          <RequireRole role="user">
            <FirstRunQuestionnaire />
          </RequireRole>
        }
      />
      <Route
        path="/personal/first/supplement"
        element={
          <RequireRole role="user">
            <FirstRunSupplement />
          </RequireRole>
        }
      />
      <Route
        path="/personal/first/result"
        element={
          <RequireRole role="user">
            <FirstRunResult />
          </RequireRole>
        }
      />

      <Route path="/personal" element={<RequireRole role="user"><Layout /></RequireRole>}>
        <Route index element={<Navigate to="/personal/dashboard" replace />} />
        <Route path="dashboard" element={<Dashboard />} />
        {/* 早期对照版首页已下线（内容已被 /personal/dashboard 覆盖），保留跳转兼容旧链接 */}
        <Route path="dashboard-v2" element={<Navigate to="/personal/dashboard" replace />} />
        {/* 个人端「心理筛查」= 原筛查 + 多模态采集 + 检索分析，五个标签页都由 ?tab= 切换。
            「检索与分析」已并入本页的 retrieval 标签，不再单独占一个菜单项。 */}
        <Route path="screening" element={<DataCollection />} />
        <Route path="data-collection" element={<Navigate to="/personal/screening" replace />} />
        {/* 旧的检索地址重定向到检索标签页（保留 q / assessmentSupplementId 等参数） */}
        <Route path="retrieval" element={<LegacyRetrievalRedirect />} />
        {/* 筛查记录：提交过的文字/语音/照片与当时结论，按日子回看。
            旧地址 /personal/diary 重定向过来，避免收藏的链接失效。 */}
        <Route path="records" element={<ScreeningRecords />} />
        <Route path="diary" element={<Navigate to="/personal/records" replace />} />
        {/* 账号设置：整页而不是弹窗，从顶栏头像菜单进来 */}
        <Route path="settings" element={<AccountSettings />} />

        <Route path="alerts" element={<Alerts />} />
        <Route path="cases" element={<Cases />} />
        {/* 智能心理助手（个人端 Agent + 知识图谱） */}
        <Route path="me/chat" element={<ChatPage />} />
        <Route path="me/kg" element={<ProfilePage />} />
        <Route path="me/feed" element={<ActionsPage />} />
        <Route path="*" element={<Navigate to="/personal/dashboard" replace />} />
      </Route>

      <Route path="/admin" element={<RequireRole role="admin"><AdminLayout /></RequireRole>}>
        <Route index element={<Navigate to="/admin/dashboard" replace />} />
        <Route path="dashboard" element={<AdminDashboard />} />
        <Route path="me/chat" element={<ChatPage />} />
        <Route path="me/kg" element={<KgPage />} />
        <Route path="me/feed" element={<FeedPage />} />
        <Route path="screening" element={<AdminScreening />} />
        <Route path="data-collection" element={<AdminDataCollection />} />
        <Route path="review" element={<AdminReview />} />
        <Route path="retrieval" element={<AdminRetrieval />} />
        <Route path="alerts" element={<LegacyAdminAlertRedirect />} />
        <Route path="cases" element={<AdminCases />} />
        <Route path="judgement" element={<LegacyAdminAlertRedirect />} />
        <Route path="agent-workbench" element={<AdminAgentWorkspace />} />
        {/* 管理端同样有整页的账号设置 */}
        <Route path="settings" element={<AccountSettings />} />
        <Route path="*" element={<Navigate to="/admin/dashboard" replace />} />
      </Route>

      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </Suspense>
  );
}
