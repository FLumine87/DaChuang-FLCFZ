import type { CollectionAnalysis } from '../services/mockApi';
import Retrieval from './Retrieval';

export default function CollectionReport({ report }: { report: CollectionAnalysis }) {
  return (
    <section aria-label="本次采集分析结果" className="space-y-3">
      <p className="text-sm font-medium text-primary-600">本次采集分析结果</p>
      {report.modality === 'image' && <p className="text-sm text-slate-500">图像匹配提供筛查参考，结合您当时的感受和实际情况进一步核实。</p>}
      {report.modality === 'audio' && <p className="text-sm text-slate-500">本次语音结果依据声音特征的检索匹配。您可补充谈话中的实际内容。</p>}
      <Retrieval key={report.supplementId} collectionReport={report} />
    </section>
  );
}
