/** Show a support prompt while a clear first-person statement is still a local draft. */
export default function CurrentSafetyNotice({ draft }: { draft: string }) {
  const statement = draft.replace(/“[^”]*”|「[^」]*」|『[^』]*』|"[^"\n]*"/g, '');
  const current = /(?:^|[。！？!?；;，,\s])我(?:现在|此刻|目前|今天|当下|眼下)(?:很|真的|有|正在)?(?:想死|不想活|想自杀|想轻生|想自伤|想伤害自己|伤害自己|自杀的?(?:想法|念头)|自伤的?(?:想法|念头)|伤害自己的念头)/;
  if (!current.test(statement.trim())) return null;
  return <div role="alert" className="mt-3 rounded-lg bg-amber-50 p-3 text-sm leading-6 text-amber-900">
    <p className="font-semibold">请现在寻求支持</p>
    <p>请联系可信任的人陪伴，并尽快联系专业人员。如果您担心自己当下的安全，请立即寻求当地紧急援助。</p>
  </div>;
}
