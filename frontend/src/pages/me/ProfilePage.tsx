import StewardPanel from '../../components/StewardPanel';
import PsychologicalOverview from '../../components/PsychologicalOverview';
import DailyQuote from '../../components/DailyQuote';
import RecentScreeningCard from '../../components/RecentScreeningCard';
import KgPage from './KgPage';

export default function ProfilePage() {
  return <div className="space-y-5">
    <div><p className="text-xs font-medium tracking-widest text-primary-600">属于您的心理健康空间</p><h1 className="mt-2 text-2xl font-semibold text-slate-900">让我陪您，看见更完整的自己</h1><p className="mt-2 text-sm text-slate-500">我的心理档案 · 您的特点、近期状态与适合您的下一步，都在这里。</p></div>
    <PsychologicalOverview />
    {/* 星图保持 620px；左右栏的弹性卡片共同吸收高度差，避免一侧底部留白。
        近期筛查按可用高度确定每页条数，其余记录分页查看。 */}
    <div className="grid items-stretch gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
      <div className="flex min-w-0 flex-col gap-5">
        <StewardPanel mode="profile" />
        <div className="min-h-0 flex-1"><DailyQuote /></div>
      </div>
      <div className="relative min-h-[940px] min-w-0">
        {/* 内框只使用外框被分配的高度，记录列表的固有高度不能再反向撑长页面。 */}
        <div className="absolute inset-0 flex min-w-0 flex-col gap-5">
          <div className="flex h-[620px] min-w-0 shrink-0 flex-col"><KgPage stewardGraph /></div>
          <RecentScreeningCard />
        </div>
      </div>
    </div>
  </div>;
}
