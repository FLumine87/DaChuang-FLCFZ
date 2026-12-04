import { Activity, ArrowRight, Moon, Sun } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import Aurora from '../components/Aurora';
import heroCalmLight from '../assets/hero-calm-light.webp';
import heroCalmDark from '../assets/hero-calm-dark.webp';
import { useTheme } from '../hooks/useTheme';
import './mobile-landing.css';

/**
 * 移动端首页（登录前）—— 一屏，不需要滚动就能点到两个入口。
 *
 * 版式按最新渲染图：品牌块 / 标题 / 定位说明整体靠上（距顶栏 40px），
 * 中间放项目现成的 hero-calm 插画（轻量、四边渐隐），两个按钮压到底部。
 * 「立即体验」接真实 /login，「了解平台」进 /intro 并打开第一章。
 */
export default function MobileHome() {
  const navigate = useNavigate();
  const { theme, toggleTheme } = useTheme();
  const dark = theme === 'dark';

  return (
    <div className="mi-page">
      <Aurora variant="calm" />

      <header className="mi-home-bar">
        <button
          type="button"
          className="mi-frame-button"
          onClick={toggleTheme}
          aria-label={dark ? '切换到浅色模式' : '切换到深色模式'}
          title={dark ? '浅色模式' : '深色模式'}
        >
          {dark ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}
        </button>
      </header>

      <div className="mi-home-body">
        <div className="mi-hero">
          <span className="mi-mark mi-mark-lg">
            <Activity aria-hidden="true" />
          </span>
          <h1>
            多模态心理筛查与
            <br />
            分级预警系统
          </h1>
          <p>
            面向校园、企业、社区的
            <br />
            心理筛查预警平台。
          </p>
        </div>

        <div className="mi-hero-art" aria-hidden="true">
          <img src={dark ? heroCalmDark : heroCalmLight} alt="" />
        </div>

        <div className="mi-home-actions">
          <button type="button" className="mi-btn mi-btn-primary" onClick={() => navigate('/login')}>
            立即体验
            <ArrowRight aria-hidden="true" />
          </button>
          <button type="button" className="mi-btn mi-btn-secondary" onClick={() => navigate('/intro')}>
            了解平台
            <ArrowRight aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
}
