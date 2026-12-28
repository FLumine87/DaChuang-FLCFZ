/**
 * 页面模块表（完整路由路径 → 动态 import）。
 *
 * App.tsx 的路由懒加载与 AppShell 的悬停/空闲预取共用同一份 loader，
 * 保证预取下载到的 chunk 正是点击时真正要加载的那一块。
 *
 * 用完整路径（含 /personal、/admin 前缀）做 key：两端都有 /screening、/cases
 * 这类同名页面，只用相对路径会撞车、预取错页面。
 */
export const pageModules = {
  '/intro': () => import('../mobile/MobileIntroPage'),
  '/selector': () => import('../pages/SystemSelector'),
  '/privacy': () => import('../pages/PrivacyPolicy'),

  '/personal/welcome': () => import('../pages/WelcomePage'),
  '/personal/first/questionnaire': () => import('../pages/first/FirstRunQuestionnaire'),
  '/personal/first/supplement': () => import('../pages/first/FirstRunSupplement'),
  '/personal/first/result': () => import('../pages/first/FirstRunResult'),
  '/personal/dashboard': () => import('../pages/Dashboard'),
  '/personal/screening': () => import('../pages/DataCollection'),
  '/personal/records': () => import('../pages/ScreeningRecords'),
  '/personal/settings': () => import('../pages/AccountSettings'),
  '/personal/alerts': () => import('../pages/Alerts'),
  '/personal/cases': () => import('../pages/Cases'),
  '/personal/me/chat': () => import('../pages/me/ChatPage'),
  '/personal/me/kg': () => import('../pages/me/ProfilePage'),
  '/personal/me/feed': () => import('../pages/me/ActionsPage'),

  '/admin/dashboard': () => import('../admin/pages/AdminDashboard'),
  '/admin/screening': () => import('../admin/pages/AdminScreening'),
  '/admin/data-collection': () => import('../admin/pages/AdminDataCollection'),
  '/admin/review': () => import('../admin/pages/AdminReview'),
  '/admin/retrieval': () => import('../admin/pages/AdminRetrieval'),
  '/admin/cases': () => import('../admin/pages/AdminCases'),
  '/admin/agent-workbench': () => import('../admin/pages/AgentWorkspaceV2'),
  '/admin/me/chat': () => import('../pages/me/ChatPage'),
  '/admin/me/kg': () => import('../pages/me/KgPage'),
  '/admin/me/feed': () => import('../pages/me/FeedPage'),
  '/admin/settings': () => import('../pages/AccountSettings'),
} as const;

export type PagePath = keyof typeof pageModules;

/**
 * 当前角色的工作区页面（按预取优先级排列）。
 * 后台静默预取按这个顺序逐个下载；已经加载过的模块（如首页）会自动秒过。
 */
export const workspacePrefetchOrder: Record<'personal' | 'admin', PagePath[]> = {
  personal: [
    '/personal/screening',
    '/personal/alerts',
    '/personal/records',
    '/personal/cases',
    '/personal/dashboard',
    '/personal/me/chat',
    '/personal/me/kg',
    '/personal/me/feed',
    '/personal/settings',
  ],
  admin: [
    '/admin/cases',
    '/admin/agent-workbench',
    '/admin/screening',
    '/admin/review',
    '/admin/retrieval',
    '/admin/data-collection',
    '/admin/dashboard',
    '/admin/settings',
  ],
};

const prefetched = new Map<string, Promise<void>>();

/**
 * 预取单个页面 chunk：同一路径只下载一次（悬停插队与后台队列共用一份记录）。
 * 失败时移除记录，允许下次重试；只下载代码模块，不触发页面渲染或任何接口请求。
 */
export function prefetchPage(path: string): Promise<void> {
  const existing = prefetched.get(path);
  if (existing) return existing;
  const load = pageModules[path as PagePath] as (() => Promise<unknown>) | undefined;
  if (!load) return Promise.resolve();
  const task = load().then(
    () => undefined,
    () => {
      prefetched.delete(path);
    },
  );
  prefetched.set(path, task);
  return task;
}
