import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowUpRight, CheckCircle2, FlaskConical, GitBranch, GitCommit, PlayCircle, RefreshCw, RotateCcw, Rocket, Send, ShieldAlert, XCircle } from 'lucide-react'
import { api, fmt } from '../lib/api'
import { useApp } from '../App'
import { useRealtime } from '../lib/rt'
import { Drawer, Modal, Panel, Loading, ErrorBox, Tabs, Badge, Field, Toggle, toast, Spinner, Empty, KV, ScoreBar } from '../lib/ui'

const EXP_TONE = { candidate: 'muted', gate_passed: 'blue', gate_failed: 'red', pending_approval: 'amber', approved: 'green', rejected: 'muted', active: 'green', shadow: 'purple' }
const VER_TONE = { draft: 'muted', candidate: 'blue', pending_approval: 'amber', approved: 'green', active: 'green', archived: 'muted', rejected: 'muted', rolled_back: 'red', shadow: 'purple' }

export default function Evolution() {
  const { meta, refreshMeta } = useApp()
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState('experiments')
  const [expDetail, setExpDetail] = useState(null)
  const [verDetail, setVerDetail] = useState(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [form, setForm] = useState({ name: '', method: 'statistical', base_version: '', start_date: '', end_date: '', top_k: 5, hypothesis: '' })
  const [review, setReview] = useState(null) // {exp, action}
  const [reason, setReason] = useState('')
  const [confirmSelf, setConfirmSelf] = useState(false)
  const [rollback, setRollback] = useState(null)
  const [rbReason, setRbReason] = useState('')
  const [busy, setBusy] = useState('')

  const load = async () => {
    try { const res = await api('/evolution/overview'); setD(res); setErr(''); setForm((f) => ({ ...f, base_version: f.base_version || res.active_strategy_version, start_date: f.start_date || res.sample_range?.min_date || '', end_date: f.end_date || res.sample_range?.max_date || '' })) } catch (e) { setErr(e.message) }
  }
  useEffect(() => { load() }, [meta?.data_mode])
  useRealtime((env) => { if (env.type === 'evolution.updated' || env.type === 'strategy.updated') load() })

  const live = meta?.data_mode === 'live' || d?.available === false
  const user = meta?.user || {}
  const isAdmin = user.role === 'admin'

  const createExp = async () => {
    setBusy('create')
    try {
      const res = await api('/evolution/experiments', { method: 'POST', body: { ...form, top_k: Number(form.top_k) } })
      toast(`实验已创建：${res.experiment.id} → 候选 ${res.experiment.candidate_version}（${res.experiment.status_label}）`, res.experiment.gates_passed ? 'ok' : 'info')
      setCreateOpen(false); setForm((f) => ({ ...f, name: '', hypothesis: '' }))
      await load(); setExpDetail(res.experiment)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const openExp = async (id) => {
    try { const res = await api('/evolution/experiments/' + id); setExpDetail(res.experiment) } catch (e) { toast(e.message, 'error') }
  }
  const submitExp = async (exp) => {
    setBusy('submit:' + exp.id)
    try {
      const res = await api(`/evolution/experiments/${exp.id}/submit`, { method: 'POST' })
      toast(`实验 ${exp.id} 已提交审批`, 'ok'); await load()
      if (expDetail?.id === exp.id) setExpDetail(res.experiment)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const submitReview = async () => {
    if (!review) return
    setBusy('review')
    try {
      const res = await api(`/evolution/experiments/${review.exp.id}/review`, { method: 'POST', body: { action: review.action, reason, confirm_self: confirmSelf } })
      toast(review.action === 'approve' ? `已批准，候选版本 ${res.experiment.candidate_version} 可启用` : `已驳回实验 ${review.exp.id}`, 'ok')
      setReview(null); setReason(''); setConfirmSelf(false); await load()
      if (expDetail?.id === review.exp.id) setExpDetail(res.experiment)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const activate = async (version, note = '') => {
    setBusy('activate:' + version)
    try {
      const res = await api(`/evolution/versions/${version}/activate`, { method: 'POST', body: { note } })
      toast(`版本 ${version} 已启用${res.recomputed ? `，已重算 ${res.recomputed.signals} 条信号` : ''}`, 'ok')
      await load(); await refreshMeta(true)
      if (verDetail?.version === version) setVerDetail(res.version)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const submitRollback = async () => {
    if (!rollback) return
    setBusy('rollback')
    try {
      const res = await api(`/evolution/versions/${rollback}/rollback`, { method: 'POST', body: { reason: rbReason } })
      toast(`已回滚至 ${rollback}${res.recomputed ? `，已重算 ${res.recomputed.signals} 条信号` : ''}`, 'ok')
      setRollback(null); setRbReason(''); await load(); await refreshMeta(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  if (!d && !err) return <Loading height={300} text="加载策略进化…" />
  if (!d && err) return <div className="page"><ErrorBox error={err} onRetry={load} /></div>

  const exps = d.experiments || []
  const vers = d.versions || []
  const pending = d.pending_approvals || []
  const shadow = d.shadow_runs || []
  const cur = d.current_params || {}
  const maxW = Math.max(1, ...Object.values(cur.weights || {}))
  const freshPending = pending.filter((e) => e.status === 'pending_approval')

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">策略进化 <span className="badge badge-gold">生效版本 {d.active_strategy_version}</span><span className="badge badge-blue">提议人与审批人分离</span></div>
          <div className="page-sub">{d.split_note} {d.approval_note} {live && ' 真实模式暂无历史样本，进化实验仅在演示模式可用。'}</div>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={load}><RefreshCw size={12} />刷新</button>
          <button className="btn btn-sm btn-primary" disabled={live} onClick={() => setCreateOpen(true)}><FlaskConical size={12} />新建实验</button>
        </div>
      </div>

      {live && <div className="callout warn">{d.note || '真实模式暂无历史样本，进化实验仅在演示模式可用。'}</div>}

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(6, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">当前生效版本</div><div className="stat-value gold">{d.active_strategy_version}</div><div className="stat-sub">{d.active_version?.name || ''}</div></div>
        <div className="stat"><div className="stat-label">生效实验</div><div className="stat-value" style={{ fontSize: 17 }}>{d.active_experiment?.id || '—'}</div><div className="stat-sub">{d.active_experiment?.base_version} → {d.active_experiment?.candidate_version}</div></div>
        <div className="stat"><div className="stat-label">待审批</div><div className={`stat-value ${freshPending.length ? 'warnc' : ''}`}>{freshPending.length}</div><div className="stat-sub">实验总数 {exps.length}</div></div>
        <div className="stat"><div className="stat-label">影子运行</div><div className="stat-value">{shadow.length}</div><div className="stat-sub">不参与实盘加分，仅观察</div></div>
        <div className="stat"><div className="stat-label">门禁未通过</div><div className="stat-value dangerc">{d.counts?.gate_failed ?? 0}</div><div className="stat-sub">版本数 {vers.length}</div></div>
        <div className="stat"><div className="stat-label">单管理员模式</div><div className="stat-value" style={{ fontSize: 17 }}>{meta?.single_admin_mode ? '已开启' : '未开启'}</div><div className="stat-sub">默认禁止自审批</div></div>
      </div>

      <Panel title="当前生效策略权重" subtitle={`参数版本 ${d.active_param_version} · 仅可通过实验/审批/启用流程修改`} extra={<Link to="/strategies/hot-stocks" className="btn btn-xs btn-ghost">查看对应热门个股 <ArrowUpRight size={11} /></Link>}>
        <div className="grid g6" style={{ gap: 8 }}>
          {Object.entries(cur.weights || {}).map(([k, w]) => (
            <div key={k} style={{ background: '#0c1320', border: '1px solid var(--line)', borderRadius: 7, padding: '8px 10px' }}>
              <div className="between"><span className="xsmall muted">{ { M: '动量强度', B: '板块共振', F: '资金交易', P: '持续性', C: '催化', Q: '流动性' }[k] }</span><span className="num bold gold">{w}%</span></div>
              <div className="mt8"><ScoreBar value={w} max={maxW} tone="good" /></div>
            </div>
          ))}
        </div>
      </Panel>

      <Tabs tabs={[
        { key: 'experiments', label: '实验列表', count: exps.length },
        { key: 'versions', label: '版本历史', count: vers.length },
        { key: 'approval', label: '审批中心', count: freshPending.length },
        { key: 'shadow', label: '影子运行', count: shadow.length },
        { key: 'rules', label: '门禁与约束' },
      ]} value={tab} onChange={setTab} />

      {tab === 'experiments' && (
        <Panel pad={false} title={`参数实验（${exps.length}）`} subtitle="方法：统计校准（确定性） / AI 辅助假设（在统计候选上生成可证伪假设，不直接改参数）">
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>实验</th><th>版本路径</th><th>方法</th><th>样本</th><th>门禁</th><th>状态</th><th>提议 / 审批</th><th className="r">操作</th></tr></thead>
            <tbody>
              {exps.map((e) => (
                <tr key={e.id} className="clickable" onClick={() => openExp(e.id)}>
                  <td><div className="name-cell"><span className="bold">{e.name}</span><small>{e.id} · {fmt.time(e.created_at)}</small></div></td>
                  <td><span className="badge badge-muted">{e.base_version}</span> <span className="dim">→</span> <span className="badge badge-gold">{e.candidate_version}</span></td>
                  <td><Badge tone={e.method === 'ai_assisted' ? 'purple' : 'blue'}>{e.method === 'ai_assisted' ? 'AI 辅助假设' : '统计校准'}</Badge></td>
                  <td className="small">{e.sample_count} 条 / {e.total_days} 日</td>
                  <td>{e.gates_passed ? <Badge tone="green"><CheckCircle2 size={11} />{e.gates_passed_count}/{e.gates_total} 通过</Badge> : <Badge tone="red"><XCircle size={11} />{e.gates_passed_count}/{e.gates_total} 通过</Badge>}{e.failed_gates?.length > 0 && <div className="xsmall dangerc mt8" style={{ marginTop: 2 }}>{e.failed_gates.map((g) => g.label || g.key).join('、')}</div>}</td>
                  <td><Badge tone={EXP_TONE[e.status] || 'muted'}>{e.status_label}</Badge></td>
                  <td className="small">{e.created_by}<div className="xsmall dim">{e.approved_by ? `审批 ${e.approved_by}` : '—'}</div></td>
                  <td className="r" onClick={(ev) => ev.stopPropagation()}>
                    <div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                      {e.can_submit && <button className="btn btn-xs btn-blue" disabled={busy === 'submit:' + e.id} onClick={() => submitExp(e)}><Send size={10} />提交审批</button>}
                      {e.can_review && <button className="btn btn-xs btn-ok" onClick={() => { setReview({ exp: e, action: 'approve' }); setReason(''); setConfirmSelf(false) }}><CheckCircle2 size={10} />审批</button>}
                      <button className="btn btn-xs" onClick={() => openExp(e.id)}>详情</button>
                    </div>
                  </td>
                </tr>
              ))}
              {exps.length === 0 && <tr><td colSpan={8} className="tbl-empty">暂无实验</td></tr>}
            </tbody>
          </table></div>
        </Panel>
      )}

      {tab === 'versions' && (
        <Panel pad={false} title={`策略版本历史（${vers.length}）`} subtitle="任何版本都不可原地修改；启用会切换当前生效参数并重算当日信号，回滚需填写原因">
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>版本</th><th>名称 / 变更摘要</th><th>父版本</th><th>状态</th><th>门禁</th><th>创建 / 审批</th><th>生效区间</th><th className="r">操作</th></tr></thead>
            <tbody>
              {vers.map((v) => (
                <tr key={v.version} className={`clickable ${verDetail?.version === v.version ? 'selected' : ''}`} onClick={() => setVerDetail(v)}>
                  <td><div className="name-cell"><span className="bold gold">{v.version}</span><small>hash {v.params_hash}</small></div></td>
                  <td className="small" style={{ maxWidth: 280 }}>{v.change_summary}{v.rollback_reason && <div className="xsmall dangerc">回滚原因：{v.rollback_reason}</div>}</td>
                  <td className="mono small">{v.parent_version || '—'}</td>
                  <td><Badge tone={VER_TONE[v.state] || 'muted'}>{v.state_label}</Badge>{v.self_approved && <div className="xsmall warnc">单管理员自审批</div>}</td>
                  <td className="small">{v.gates?.passed ? <span className="okc">{v.gates.passed_count}/{v.gates.total} 通过</span> : <span className="dangerc">{v.gates?.passed_count ?? 0}/{v.gates?.total ?? 0} 未通过</span>}</td>
                  <td className="small">{v.created_by}<div className="xsmall dim">{v.created_at ? fmt.time(v.created_at) : ''} {v.approved_by ? `· 批 ${v.approved_by}` : ''}</div></td>
                  <td className="small mono">{v.effective_from ? v.effective_from.slice(5, 16).replace('T', ' ') : '—'}</td>
                  <td className="r" onClick={(ev) => ev.stopPropagation()}>
                    <div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                      {v.can_activate && <button className="btn btn-xs btn-primary" disabled={busy === 'activate:' + v.version} onClick={() => activate(v.version, '手动启用')}><Rocket size={10} />启用</button>}
                      {v.can_rollback && v.state !== 'rolled_back' && v.state !== 'archived' && <button className="btn btn-xs btn-danger" onClick={() => { setRollback(v.version); setRbReason('') }}><RotateCcw size={10} />回滚</button>}
                      {v.state === 'archived' && <button className="btn btn-xs" onClick={() => { setRollback(v.version); setRbReason('') }}><RotateCcw size={10} />回滚至此</button>}
                      <button className="btn btn-xs" onClick={() => setVerDetail(v)}>参数</button>
                    </div>
                  </td>
                </tr>
              ))}
              {vers.length === 0 && <tr><td colSpan={8} className="tbl-empty">暂无版本</td></tr>}
            </tbody>
          </table></div>
        </Panel>
      )}

      {tab === 'approval' && (
        <Panel title={`待审批实验（${freshPending.length}）`} subtitle="审批人必须与提议人不同；如为单管理员环境，需先在「系统设置 → 基本设置」开启单管理员模式并在审批时显式确认自审批（写入审计）">
          {freshPending.length === 0 ? <Empty text="当前没有待审批的实验" height={140} /> : (
            <div className="col" style={{ gap: 10 }}>
              {freshPending.map((e) => (
                <div key={e.id} className="chain-card" style={{ cursor: 'default' }}>
                  <div className="between wrap" style={{ alignItems: 'flex-start' }}>
                    <div>
                      <div className="bold">{e.id} · {e.name}</div>
                      <div className="entity-meta" style={{ marginTop: 5 }}>
                        <span className="badge badge-muted">{e.base_version} → <b className="gold">{e.candidate_version}</b></span>
                        <Badge tone={e.gates_passed ? 'green' : 'red'}>门禁 {e.gates_passed_count}/{e.gates_total}</Badge>
                        <span>提议人 {e.created_by}</span><span>样本 {e.sample_count} 条 / {e.total_days} 日</span>
                        {e.created_by === user.username && <span className="badge badge-amber">你提议的实验 · 需他人审批</span>}
                      </div>
                      <div className="note mt8">{e.hypothesis}{e.ai_hypothesis ? ` ｜ AI 假设：${e.ai_hypothesis}` : ''}</div>
                    </div>
                    <div className="row" style={{ gap: 6 }}>
                      <button className="btn btn-sm btn-ok" onClick={() => { setReview({ exp: e, action: 'approve' }); setReason(''); setConfirmSelf(false) }}><CheckCircle2 size={12} />通过</button>
                      <button className="btn btn-sm btn-danger" onClick={() => { setReview({ exp: e, action: 'reject' }); setReason(''); setConfirmSelf(false) }}><XCircle size={12} />驳回</button>
                    </div>
                  </div>
                  {e.diff?.length > 0 && (
                    <table className="tbl compact mt8"><thead><tr><th>参数</th><th className="r">原值</th><th className="r">候选值</th><th className="r">变动</th></tr></thead>
                      <tbody>{e.diff.map((df) => <tr key={df.path}><td className="mono small">{df.path}</td><td className="r num">{df.before}</td><td className="r num gold">{df.after}</td><td className={`r num ${fmt.pctClass(df.pct)}`}>{fmt.pct((df.pct ?? 0) * 100, 1)}</td></tr>)}</tbody>
                    </table>
                  )}
                </div>
              ))}
            </div>
          )}
        </Panel>
      )}

      {tab === 'shadow' && (
        <Panel title={`影子运行（${shadow.length}）`} subtitle="影子版本用真实/演示行情同步计算评分但不影响榜单，完成后由人工决定是否提交审批">
          {shadow.length === 0 ? <Empty text="当前没有影子运行中的实验" height={120} /> : shadow.map((e) => {
            const sh = e.shadow || {}
            const pct = sh.progress ?? sh.progress_pct ?? 0
            return (
              <div key={e.id} className="chain-card" style={{ cursor: 'default', marginBottom: 8 }}>
                <div className="between wrap"><div><b>{e.id} · {e.name}</b> <span className="badge badge-purple">影子 {e.candidate_version}</span></div><button className="btn btn-xs" onClick={() => openExp(e.id)}>详情</button></div>
                <div className="progress mt8"><div style={{ width: `${Math.min(100, pct)}%` }} /></div>
                <div className="note mt8">进度 {fmt.num(pct, 0)}%{sh.days !== undefined ? ` · ${sh.days}/${sh.required_days ?? '—'} 交易日` : ''}{sh.signals !== undefined ? ` · ${sh.signals} 信号` : ''} · 门禁 {e.gates_passed_count}/{e.gates_total}</div>
              </div>
            )
          })}
        </Panel>
      )}

      {tab === 'rules' && (
        <div className="grid g2">
          <Panel title="样本外门禁（10 项全过才可提交审批）">
            <table className="tbl compact"><thead><tr><th>门禁</th><th>规则</th></tr></thead><tbody>{(d.gates_definition || []).map((g) => <tr key={g.key}><td><b>{g.label}</b><div className="xsmall dim mono">{g.key}</div></td><td className="small">{g.rule}</td></tr>)}</tbody></table>
          </Panel>
          <div className="col" style={{ gap: 12 }}>
            <Panel title="演进约束">
              <div className="col" style={{ gap: 0 }}>{Object.entries(d.constraints || {}).map(([k, v]) => <KV key={k} label={ { min_days: '最少交易日', min_samples: '最少样本', min_out_of_sample_days: '最少样本外交易日', min_out_of_sample_signals: '最少样本外信号', max_weight_delta_ratio: '单维权重大幅变动上限', shadow_days: '影子运行交易日', shadow_signals: '影子运行信号数' }[k] || k }><span className="num">{typeof v === 'number' && k.includes('ratio') ? `${v * 100}%` : v}</span></KV>)}</div>
            </Panel>
            <Panel title="可选方法">
              {(d.methods || []).map((m) => <div key={m.key} className="kv"><span className="kv-k">{m.label}</span><span className="kv-v small">{m.desc}</span></div>)}
              <div className="note mt8">流程：新建实验（生成候选参数 + 走步回测 + 10 项门禁）→ 自动通过则「门禁通过」→ 提交审批（pending_approval）→ 审批通过（candidate version 变为 approved）→ 启用（active，重算当日信号；原版本归档）→ 如需撤销：回滚到任一历史版本（需理由并写入审计）。</div>
            </Panel>
          </div>
        </div>
      )}

      {/* 新建实验 */}
      <Modal open={createOpen} onClose={() => !busy && setCreateOpen(false)} title="新建策略进化实验" width={640}
        footer={<><button className="btn" disabled={busy === 'create'} onClick={() => setCreateOpen(false)}>取消</button><button className="btn btn-primary" disabled={busy === 'create' || live} onClick={createExp}>{busy === 'create' ? <><Spinner />回测与门禁评估中…</> : <><FlaskConical size={13} />创建并评估</>}</button></>}>
        <div className="col" style={{ gap: 10 }}>
          <div className="callout info">样本区间 {d.sample_range?.min_date} ~ {d.sample_range?.max_date}（{d.sample_range?.trading_days} 个交易日），按 60/20/20 时间顺序切分，只在样本外评估门禁。新建实验不会影响当前生效策略。</div>
          <div className="form-grid">
            <div className="full"><Field label="实验名称" hint="可选"><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="例如：动量权重增强实验" /></Field></div>
            <Field label="方法"><select value={form.method} onChange={(e) => setForm({ ...form, method: e.target.value })}><option value="statistical">统计校准（确定性）</option><option value="ai_assisted">AI 辅助假设</option></select></Field>
            <Field label="基准版本"><input value={form.base_version} disabled /></Field>
            <Field label="开始日期"><input type="date" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></Field>
            <Field label="结束日期"><input type="date" value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></Field>
            <Field label="Top K"><input type="number" min={1} max={20} value={form.top_k} onChange={(e) => setForm({ ...form, top_k: e.target.value })} /></Field>
            <div className="full"><Field label="研究假设" hint="可选，AI 方法会补充可证伪假设"><textarea value={form.hypothesis} onChange={(e) => setForm({ ...form, hypothesis: e.target.value })} placeholder="例如：提高板块共振权重可提升样本外 IC，同时换手不显著上升" /></Field></div>
          </div>
          <div className="note">候选参数由特征秩相关相对强弱在 ±30% 边界内生成，残差由 Q（流动性）吸收；若样本外门禁未通过，实验仍会保留供复核，但不能提交审批。</div>
        </div>
      </Modal>

      {/* 审批弹窗 */}
      <Modal open={!!review} onClose={() => !busy && setReview(null)} title={review ? `${review.action === 'approve' ? '审批通过' : '驳回'} · ${review.exp.id}` : ''}
        footer={<><button className="btn" disabled={busy === 'review'} onClick={() => setReview(null)}>取消</button><button className={`btn ${review?.action === 'approve' ? 'btn-primary' : 'btn-danger'}`} disabled={busy === 'review' || (review?.action === 'reject' && reason.trim().length < 2)} onClick={submitReview}>{busy === 'review' ? <Spinner /> : (review?.action === 'approve' ? '确认通过' : '确认驳回')}</button></>}>
        {review && (
          <div className="col" style={{ gap: 10 }}>
            <div className="small">{review.exp.name} · <b className="gold">{review.exp.candidate_version}</b> · 门禁 {review.exp.gates_passed_count}/{review.exp.gates_total} · 提议人 {review.exp.created_by}</div>
            {review.exp.created_by === user.username && (
              <div className="callout warn">
                <b>自审批限制：</b>你正是该实验的提议人。默认禁止自审批；仅当管理员已在「系统设置」开启单管理员模式时，才能在此显式确认自审批（将记录 self_approved 与审计日志）。
                {!meta?.single_admin_mode && <div className="mt8">当前<b>未开启</b>单管理员模式：提交会被系统拒绝（403）。请由其他管理员账号审批，或先在系统设置中开启单管理员模式。</div>}
                {meta?.single_admin_mode && <div className="mt8"><Toggle checked={confirmSelf} onChange={setConfirmSelf} label="我确认以单管理员模式自审批，并承担审计责任" /></div>}
              </div>
            )}
            <Field label={review.action === 'approve' ? '审批意见（可选）' : '驳回原因（至少 2 个字）'}>
              <textarea value={reason} onChange={(e) => setReason(e.target.value)} placeholder={review.action === 'approve' ? '例如：样本外 IC 与回撤均不劣化，同意上线观察' : '例如：样本外 TopK 胜率下降超出容忍范围'} />
            </Field>
            {review.exp.diff?.length > 0 && <div className="tbl-wrap"><table className="tbl compact"><thead><tr><th>参数</th><th className="r">原值</th><th className="r">候选值</th><th className="r">变动</th></tr></thead><tbody>{review.exp.diff.map((df) => <tr key={df.path}><td className="mono small">{df.path}</td><td className="r num">{df.before}</td><td className="r num gold">{df.after}</td><td className={`r num ${fmt.pctClass(df.pct)}`}>{fmt.pct((df.pct ?? 0) * 100, 1)}</td></tr>)}</tbody></table></div>}
          </div>
        )}
      </Modal>

      {/* 回滚弹窗 */}
      <Modal open={!!rollback} onClose={() => !busy && setRollback(null)} title={`回滚至版本 ${rollback || ''}`}
        footer={<><button className="btn" disabled={busy === 'rollback'} onClick={() => setRollback(null)}>取消</button><button className="btn btn-danger" disabled={busy === 'rollback' || rbReason.trim().length < 2} onClick={submitRollback}>{busy === 'rollback' ? <Spinner /> : <><RotateCcw size={13} />确认回滚</>}</button></>}>
        <div className="col" style={{ gap: 8 }}>
          <div className="callout warn">回滚会将当前生效版本标记为 rolled_back，并把 <b>{rollback}</b> 恢复为生效版本；随后立即用该版本参数重算当日热门个股信号。当前生效版本：<b>{d.active_strategy_version}</b>。</div>
          <Field label="回滚原因（至少 2 个字，写入审计）"><textarea value={rbReason} onChange={(e) => setRbReason(e.target.value)} placeholder="例如：新版本在扩散日把高位炸板股误列为核心，风险暴露超限" /></Field>
        </div>
      </Modal>

      {/* 实验详情抽屉 */}
      <Drawer open={!!expDetail} onClose={() => setExpDetail(null)} width={760}
        title={expDetail ? `${expDetail.id} · ${expDetail.name}` : ''}
        subtitle={expDetail ? `${expDetail.base_version} → ${expDetail.candidate_version} · ${expDetail.method === 'ai_assisted' ? 'AI 辅助假设' : '统计校准'} · ${expDetail.status_label}` : ''}
        footer={expDetail ? (
          <>
            {expDetail.can_submit && <button className="btn btn-blue" disabled={busy === 'submit:' + expDetail.id} onClick={() => submitExp(expDetail)}><Send size={13} />提交审批</button>}
            {expDetail.can_review && <button className="btn btn-ok" onClick={() => { setReview({ exp: expDetail, action: 'approve' }); setReason(''); setConfirmSelf(false) }}><CheckCircle2 size={13} />通过</button>}
            {expDetail.can_review && <button className="btn btn-danger" onClick={() => { setReview({ exp: expDetail, action: 'reject' }); setReason(''); setConfirmSelf(false) }}><XCircle size={13} />驳回</button>}
          </>
        ) : null}>
        {expDetail && (
          <div className="col" style={{ gap: 12 }}>
            <div className="row wrap" style={{ gap: 6 }}>
              <Badge tone={EXP_TONE[expDetail.status] || 'muted'}>{expDetail.status_label}</Badge>
              <span className="badge badge-muted">样本 {expDetail.sample_count} 条 / {expDetail.total_days} 交易日</span>
              <span className="badge badge-muted">{expDetail.sample_window}</span>
              <span className="chip static">提议 {expDetail.created_by}</span>{expDetail.approved_by && <span className="chip static">审批 {expDetail.approved_by}</span>}
            </div>
            {expDetail.reject_reason && <div className="callout danger">驳回原因：{expDetail.reject_reason}</div>}
            {expDetail.ai_hypothesis && <div className="callout" style={{ whiteSpace: 'pre-wrap' }}><b>AI 假设（不参与数值计算）：</b><br />{expDetail.ai_hypothesis}</div>}
            <div>
              <div className="bold mb8">时间切分（严禁随机划分）</div>
              <div className="grid g3" style={{ gap: 8 }}>
                {Object.entries(expDetail.split || {}).map(([k, v]) => (
                  <div key={k} className="stat" style={{ padding: '8px 10px' }}>
                    <div className="stat-label">{ { train: '训练集 60%', validation: '验证集 20%', out_of_sample: '样本外 20%' }[k] || k }</div>
                    <div className="num" style={{ fontSize: 15 }}>{v.start} ~ {v.end}</div>
                    <div className="stat-sub">{v.days} 个交易日</div>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <div className="bold mb8 row">样本外门禁 {expDetail.gates_passed ? <Badge tone="green"><CheckCircle2 size={11} />全部通过</Badge> : <Badge tone="red"><XCircle size={11} />未通过</Badge>} <span className="note" style={{ fontWeight: 400 }}>{expDetail.gates_passed_count} / {expDetail.gates_total}</span></div>
              <div className="tbl-wrap"><table className="tbl compact">
                <thead><tr><th>门禁</th><th className="r">基准</th><th className="r">候选</th><th>阈值</th><th>结果</th><th>说明</th></tr></thead>
                <tbody>{(expDetail.gates?.items || []).map((g) => (
                  <tr key={g.key}>
                    <td><b>{g.label}</b><div className="xsmall dim mono">{g.key}</div></td>
                    <td className="r num">{typeof g.base === 'number' ? fmt.num(g.base, 4) : g.base ?? '—'}</td>
                    <td className="r num bold">{typeof g.candidate === 'number' ? fmt.num(g.candidate, 4) : g.candidate ?? '—'}</td>
                    <td className="small muted">{g.threshold}</td>
                    <td>{g.passed ? <Badge tone="green">通过</Badge> : <Badge tone="red">未通过</Badge>}</td>
                    <td className="xsmall muted">{g.detail}</td>
                  </tr>
                ))}</tbody>
              </table></div>
              {expDetail.gates?.note && <div className="note mt8">{expDetail.gates.note}</div>}
              {expDetail.gates?.constraints && <div className="note mt8">本次约束：{Object.entries(expDetail.gates.constraints).map(([k, v]) => `${k}=${v}`).join(' · ')}</div>}
            </div>
            <div>
              <div className="bold mb8">参数差异（候选 vs 基准）</div>
              {(expDetail.diff || []).length === 0 ? <div className="note">候选参数与基准一致。</div> : (
                <table className="tbl compact"><thead><tr><th>参数路径</th><th className="r">基准</th><th className="r">候选</th><th className="r">变化</th></tr></thead>
                  <tbody>{expDetail.diff.map((df) => <tr key={df.path}><td className="mono small">{df.path}</td><td className="r num">{df.before}</td><td className="r num gold">{df.after}</td><td className={`r num ${fmt.pctClass(df.pct)}`}>{fmt.pct((df.pct ?? 0) * 100, 1)}</td></tr>)}</tbody>
                </table>
              )}
            </div>
            {(expDetail.shadow && Object.keys(expDetail.shadow).length > 0) && (
              <div><div className="bold mb8">影子运行</div><div className="code">{JSON.stringify(expDetail.shadow, null, 2)}</div></div>
            )}
            <div>
              <div className="bold mb8">回测报告摘录</div>
              <div className="code" style={{ maxHeight: 220 }}>{JSON.stringify(expDetail.report || {}, null, 2).slice(0, 4000)}</div>
            </div>
            <div className="note">门禁评估完全基于样本外（时间末端 20%）数据；候选参数只有在全部 10 项门禁通过后才允许提交审批。</div>
          </div>
        )}
      </Drawer>

      {/* 版本详情抽屉 */}
      <Drawer open={!!verDetail} onClose={() => setVerDetail(null)} width={680}
        title={verDetail ? `策略版本 ${verDetail.version}` : ''} subtitle={verDetail ? `${verDetail.name} · ${verDetail.state_label} · hash ${verDetail.params_hash}` : ''}
        footer={verDetail ? (
          <>
            {verDetail.can_activate && <button className="btn btn-primary" disabled={busy === 'activate:' + verDetail.version} onClick={() => activate(verDetail.version, '版本详情页启用')}><Rocket size={13} />启用该版本</button>}
            {verDetail.state !== 'active' && <button className="btn btn-danger" onClick={() => { setRollback(verDetail.version); setRbReason('') }}><RotateCcw size={13} />回滚至此版本</button>}
          </>
        ) : null}>
        {verDetail && (
          <div className="col" style={{ gap: 10 }}>
            <div className="row wrap" style={{ gap: 6 }}>
              <Badge tone={VER_TONE[verDetail.state] || 'muted'}>{verDetail.state_label}</Badge>
              <span className="badge badge-muted">父版本 {verDetail.parent_version || '—'}</span>
              {verDetail.self_approved && <Badge tone="amber">单管理员自审批</Badge>}
              {verDetail.can_activate && <Badge tone="green">已批准，可启用</Badge>}
            </div>
            <div className="callout small">{verDetail.change_summary || '—'}</div>
            {verDetail.notes && <div className="note">{verDetail.notes}</div>}
            {verDetail.rollback_reason && <div className="callout danger">回滚原因：{verDetail.rollback_reason}</div>}
            <div>
              <div className="bold mb8">权重（M 动量 / B 板块 / F 资金 / P 持续性 / C 催化 / Q 流动性）</div>
              <div className="grid g6" style={{ gap: 6 }}>{Object.entries(verDetail.resolved_params?.weights || {}).map(([k, w]) => <div key={k} className="stat" style={{ padding: '6px 8px' }}><div className="stat-label">{k}</div><div className="stat-value gold" style={{ fontSize: 16 }}>{w}%</div></div>)}</div>
            </div>
            <div>
              <div className="bold mb8">门禁（{verDetail.gates?.passed_count ?? 0}/{verDetail.gates?.total ?? 0} 通过）</div>
              {(verDetail.gates?.items || []).length === 0 ? <div className="note">该版本未绑定门禁评估记录。</div> : (
                <table className="tbl compact"><thead><tr><th>门禁</th><th className="r">基准</th><th className="r">候选</th><th>结果</th></tr></thead>
                  <tbody>{(verDetail.gates?.items || []).map((g) => <tr key={g.key}><td>{g.label || g.key}</td><td className="r num">{typeof g.base === 'number' ? fmt.num(g.base, 4) : g.base ?? '—'}</td><td className="r num">{typeof g.candidate === 'number' ? fmt.num(g.candidate, 4) : g.candidate ?? '—'}</td><td>{g.passed ? <Badge tone="green">通过</Badge> : <Badge tone="red">未通过</Badge>}</td></tr>)}</tbody>
                </table>
              )}
            </div>
            {(verDetail.metrics && Object.keys(verDetail.metrics).length > 0) && <div><div className="bold mb8">评估指标</div><div className="code" style={{ maxHeight: 160 }}>{JSON.stringify(verDetail.metrics, null, 2)}</div></div>}
            <div><div className="bold mb8">完整参数</div><div className="code" style={{ maxHeight: 240 }}>{JSON.stringify(verDetail.resolved_params || {}, null, 2)}</div></div>
            <div className="note">创建 {verDetail.created_by} · {fmt.time(verDetail.created_at)}{verDetail.approved_by ? ` · 审批 ${verDetail.approved_by} · ${fmt.time(verDetail.approved_at)}` : ''}{verDetail.effective_from ? ` · 生效 ${fmt.time(verDetail.effective_from)}` : ''}</div>
          </div>
        )}
      </Drawer>
    </div>
  )
}
