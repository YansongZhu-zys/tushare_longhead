import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { CalendarPlus, Clock, Edit3, Eye, Play, PlayCircle, RefreshCw, RotateCcw, Save, StopCircle, Timer, Zap } from 'lucide-react'
import { api, fmt } from '../lib/api'
import { useApp } from '../App'
import { useRealtime } from '../lib/rt'
import { Drawer, Modal, Panel, Loading, ErrorBox, Tabs, Badge, Field, Toggle, toast, Spinner, Empty, KV, Spinner as Spin } from '../lib/ui'

const RUN_TONE = { success: 'green', failed: 'red', partial: 'amber', waiting: 'amber', skipped: 'muted', running: 'blue', queued: 'blue', cancelled: 'muted' }
const RUN_LABEL = { success: '成功', failed: '失败', partial: '部分成功', waiting: '等待数据', skipped: '已跳过', running: '运行中', queued: '排队中', cancelled: '已取消' }
const CAT_LABEL = { preopen: '盘前', intraday: '盘中', eod: '收盘', weekly: '周度进化', maintenance: '维护' }
const CAT_ORDER = ['preopen', 'intraday', 'eod', 'weekly', 'maintenance']

export default function Jobs() {
  const { meta } = useApp()
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState('jobs')
  const [f, setF] = useState({ job_key: '', status: '', date: '', q: '' })
  const [runs, setRuns] = useState(null)
  const [runsLoading, setRunsLoading] = useState(false)
  const [offset, setOffset] = useState(0)
  const [runDetail, setRunDetail] = useState(null)
  const [edit, setEdit] = useState(null)
  const [busy, setBusy] = useState('')
  const [bfOpen, setBfOpen] = useState(false)
  const [bf, setBf] = useState({ job_key: 'J14', date_from: '2026-12-14', date_to: '2026-12-18', mode: 'dry_run', reason: '' })
  const [bfs, setBfs] = useState([])
  const limit = 20

  const load = async () => {
    try { setD(await api('/jobs')); setErr('') } catch (e) { setErr(e.message) }
    try { setBfs((await api('/jobs/backfills')).items || []) } catch (e) { /* ignore */ }
  }
  const loadRuns = async (newOffset = offset) => {
    setRunsLoading(true)
    const qs = new URLSearchParams({ limit, offset: newOffset })
    Object.entries(f).forEach(([k, v]) => { if (v) qs.set(k, v) })
    try { setRuns(await api('/jobs/runs?' + qs.toString())) } catch (e) { toast(e.message, 'error') } finally { setRunsLoading(false) }
  }
  useEffect(() => { load() }, [])
  useEffect(() => { const t = setTimeout(() => { setOffset(0); loadRuns(0) }, 150); return () => clearTimeout(t) }, [f.job_key, f.status, f.date, f.q])
  useEffect(() => { loadRuns(offset) }, [offset])
  useRealtime((env) => { if (['job.started', 'job.finished', 'job.updated'].includes(env.type)) { load(); loadRuns(offset) } })

  const act = async (key, fn, okMsg) => {
    setBusy(key)
    try { const res = await fn(); toast(typeof okMsg === 'function' ? okMsg(res) : okMsg, 'ok'); await load(); await loadRuns(offset); return res } catch (e) { toast(e.message, 'error'); return null } finally { setBusy('') }
  }
  const runJob = (j, force = false) => act('run:' + j.job_key, () => api(`/jobs/${j.job_key}/run`, { method: 'POST', body: { force } }),
    (res) => res.deduplicated ? `${j.job_key} 幂等命中：返回今日已有运行 ${res.run.id}，未重复执行` : `${j.job_key} 已运行：${RUN_LABEL[res.run.status] || res.run.status}`)
  const retryRun = (r) => act('retry:' + r.id, () => api(`/jobs/runs/${r.id}/retry`, { method: 'POST' }), (res) => `已创建重试运行 ${res.run.id}：${RUN_LABEL[res.run.status] || res.run.status}`)
  const cancelRun = (r) => act('cancel:' + r.id, () => api(`/jobs/runs/${r.id}/cancel`, { method: 'POST' }), (res) => `运行 ${res.run.id} 已${RUN_LABEL[res.run.status] || res.run.status}`)
  const runAll = () => act('runall', () => api('/jobs/run-all', { method: 'POST', body: {} }), (res) => `今日全流程模拟完成：成功 ${res.summary.success ?? 0} · 部分 ${res.summary.partial ?? 0} · 等待 ${res.summary.waiting ?? 0} · 失败 ${res.summary.failed ?? 0}`)
  const openRun = async (id) => { try { setRunDetail(await api('/jobs/runs/' + id)) } catch (e) { toast(e.message, 'error') } }
  const saveEdit = async () => {
    if (!edit) return
    setBusy('edit')
    try {
      const res = await api('/jobs/' + edit.job_key, { method: 'PUT', body: { cron: edit.cron, timeout_s: Number(edit.timeout_s), max_retries: Number(edit.max_retries), enabled: edit.enabled } })
      toast(`${edit.job_key} 已保存，下次运行 ${fmt.time(res.next_run)}`, 'ok'); setEdit(null); await load()
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const submitBackfill = async () => {
    setBusy('bf')
    try {
      const res = await api('/jobs/backfill', { method: 'POST', body: { ...bf, reason: bf.reason || '手动补数' } })
      toast(`补数任务 ${res.backfill.id}：${res.backfill.status === 'precheck_only' ? '预检完成（未执行）' : res.backfill.status}`, 'ok')
      setBfOpen(false); await load()
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  if (!d && !err) return <Loading height={300} text="加载定时任务…" />
  if (!d && err) return <div className="page"><ErrorBox error={err} onRetry={load} /></div>

  const jobs = d.jobs || []
  const jobKeys = jobs.map((j) => ({ key: j.job_key, name: j.name }))
  const st = d.scheduler || {}
  const sum = d.summary || {}
  const byCat = CAT_ORDER.map((c) => ({ cat: c, label: CAT_LABEL[c], items: jobs.filter((j) => j.category === c) }))
  const counts = { success: 0, failed: 0, partial: 0, waiting: 0, skipped: 0, cancelled: 0, running: 0 }
  jobs.forEach((j) => { const s = j.last_run?.status; if (s && counts[s] !== undefined) counts[s]++ })
  const runItems = runs?.items || []
  const total = runs?.total || 0

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">定时任务 <span className="badge badge-blue">{d.mode === 'demo' ? '演示模式 · 手动触发' : '真实模式 · 自动调度'}</span><span className="badge badge-muted">J01–J24</span></div>
          <div className="page-sub">{st.note} 调度器：{st.enabled ? '已启用' : '已关闭'} · 时区 {st.timezone} · 最近检查 {fmt.time(st.last_check) || '—'} · 已调度 {st.scheduled_runs ?? 0} 次。{d.idempotency_note}</div>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={() => { load(); loadRuns(offset) }}><RefreshCw size={12} />刷新</button>
          <button className="btn btn-sm" onClick={() => { setBfOpen(true); setBf({ job_key: 'J14', date_from: '2026-12-14', date_to: '2026-12-18', mode: 'dry_run', reason: '' }) }}><CalendarPlus size={12} />补数预检</button>
          <button className="btn btn-sm btn-primary" disabled={busy === 'runall'} onClick={runAll}>{busy === 'runall' ? <Spinner size={12} /> : <Zap size={12} />}一键模拟今日全流程</button>
        </div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(7, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">任务总数</div><div className="stat-value">{d.total}</div><div className="stat-sub">启用 {d.enabled} 个</div></div>
        <div className="stat"><div className="stat-label">成功（最近一次）</div><div className="stat-value okc">{counts.success}</div></div>
        <div className="stat"><div className="stat-label">失败</div><div className="stat-value dangerc">{counts.failed}</div></div>
        <div className="stat"><div className="stat-label">部分成功</div><div className="stat-value warnc">{counts.partial}</div></div>
        <div className="stat"><div className="stat-label">等待数据</div><div className="stat-value warnc">{counts.waiting}</div></div>
        <div className="stat"><div className="stat-label">运行记录</div><div className="stat-value">{sum.runs_total ?? 0}</div><div className="stat-sub">累计 · 最近 {fmt.time(sum.last_run_at) || '—'}</div></div>
        <div className="stat"><div className="stat-label">系统时钟</div><div className="stat-value" style={{ fontSize: 15, paddingTop: 5 }}>{meta?.trade_date}</div><div className="stat-sub">{meta?.session}</div></div>
      </div>

      <Tabs tabs={[{ key: 'jobs', label: '任务与 DAG', count: jobs.length }, { key: 'runs', label: '运行历史', count: sum.runs_total ?? 0 }, { key: 'backfills', label: '补数记录', count: bfs.length }, { key: 'sched', label: '调度配置' }]} value={tab} onChange={setTab} />

      {tab === 'jobs' && (
        <>
          <Panel title="任务 DAG（按阶段）" subtitle={`依赖边 ${d.dag?.length ?? 0} 条 · 节点颜色 = 最近一次运行状态；点击节点运行（手动）`} >
            <div className="dag-wrap">
              {byCat.map((g) => (
                <div key={g.cat} className="dag-col">
                  <h5>{g.label} · {g.items.length} 项</h5>
                  {g.items.map((j) => {
                    const ls = j.last_run?.status
                    return (
                      <div key={j.job_key} className={`dag-node ${ls === 'failed' ? 'failed' : ls === 'success' ? 'success' : ''}`} title={`${j.job_key} ${j.name}｜cron ${j.cron}｜依赖 ${(j.deps || []).join(', ') || '无'}`}>
                        <span className="jk">{j.job_key}</span>
                        <span className="grow" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{j.name}</span>
                        {ls ? <span className={`vbadge ${RUN_TONE[ls] === 'green' ? 'v-ok' : RUN_TONE[ls] === 'red' ? 'v-conflict' : RUN_TONE[ls] === 'amber' ? 'v-prov' : 'v-single'}`}>{RUN_LABEL[ls]}</span> : <span className="vbadge v-missing">未运行</span>}
                      </div>
                    )
                  })}
                </div>
              ))}
            </div>
          </Panel>
          <Panel pad={false} title={`任务列表（${jobs.length}）`} subtitle="Cron 为 Asia/Shanghai；演示模式不自动调度，支持手动触发；同一任务 + 交易日默认幂等">
            <div className="tbl-wrap">
              <table className="tbl">
                <thead><tr><th>任务</th><th>阶段</th><th>调度（Cron）</th><th>依赖</th><th className="r">超时/重试</th><th>最近运行</th><th>下次运行</th><th className="r">操作</th></tr></thead>
                <tbody>
                  {jobs.map((j) => {
                    const lr = j.last_run
                    return (
                      <tr key={j.job_key}>
                        <td><div className="name-cell"><span className="bold"><span className="gold mono">{j.job_key}</span> {j.name} {j.critical && <Badge tone="red">关键</Badge>} {!j.enabled && <Badge tone="muted">停用</Badge>}</span><small>{j.description}</small></div></td>
                        <td><Badge tone="muted">{CAT_LABEL[j.category] || j.category}</Badge></td>
                        <td><div className="mono small">{j.cron}</div><div className="xsmall dim">{j.schedule_human}</div></td>
                        <td className="mono xsmall">{(j.deps || []).join(', ') || '—'}</td>
                        <td className="r num small">{j.timeout_s}s / {j.max_retries}</td>
                        <td>{lr ? <Badge tone={RUN_TONE[lr.status] || 'muted'}>{RUN_LABEL[lr.status] || lr.status}</Badge> : <span className="dim small">未运行</span>}{lr && <div className="xsmall dim">{fmt.time(lr.started_at || lr.created_at)} · {lr.id}</div>}</td>
                        <td className="small mono">{j.next_run ? fmt.time(j.next_run) : '—'}</td>
                        <td className="r">
                          <div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                            <button className="btn btn-xs btn-primary" disabled={busy === 'run:' + j.job_key || j.running} onClick={() => runJob(j, false)}>{busy === 'run:' + j.job_key ? <Spinner size={10} /> : <Play size={10} />}{j.running ? '运行中' : '运行'}</button>
                            <button className="btn btn-xs" disabled={busy === 'run:' + j.job_key} title="忽略幂等，强制生成一次新运行" onClick={() => runJob(j, true)}><RotateCcw size={10} />强制</button>
                            <button className="btn btn-xs" onClick={() => setEdit({ ...j })}><Edit3 size={10} />编辑</button>
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </Panel>
        </>
      )}

      {tab === 'runs' && (
        <Panel pad={false} title={`运行历史（${total}）`}>
          <div className="panel-body row wrap" style={{ gap: 8 }}>
            <select value={f.job_key} onChange={(e) => setF({ ...f, job_key: e.target.value })} style={{ width: 190 }}><option value="">全部任务</option>{jobKeys.map((j) => <option key={j.key} value={j.key}>{j.key} · {j.name}</option>)}</select>
            <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })} style={{ width: 130 }}><option value="">全部状态</option>{Object.entries(RUN_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
            <input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} style={{ width: 140 }} />
            <input className="search-inline" placeholder="运行 ID / 操作人 / 错误" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
            <button className="btn btn-sm btn-ghost" onClick={() => { setF({ job_key: '', status: '', date: '', q: '' }); setOffset(0) }}>重置</button>
          </div>
          {runsLoading && !runs ? <Loading /> : (
            <div className="tbl-wrap" style={{ maxHeight: 560 }}>
              <table className="tbl">
                <thead><tr><th>运行 ID</th><th>任务</th><th>交易日</th><th>触发</th><th>状态</th><th>尝试</th><th>开始 / 结束</th><th className="r">耗时</th><th>错误摘要</th><th className="r">操作</th></tr></thead>
                <tbody>
                  {runItems.map((r) => (
                    <tr key={r.id} className="clickable" onClick={() => openRun(r.id)}>
                      <td className="mono small">{r.id}{r.parent_run_id && <div className="xsmall dim">↳ {r.parent_run_id}</div>}</td>
                      <td><div className="name-cell"><span><b className="gold mono">{r.job_key}</b> {r.job_name}</span><small>{CAT_LABEL[r.category] || r.category}</small></div></td>
                      <td className="mono small">{r.trade_date}</td>
                      <td className="small">{ { manual: '手动', scheduled: '定时', retry: '重试', api: '接口', event: '事件' }[r.trigger_type] || r.trigger_type }{r.operator && <div className="xsmall dim">{r.operator}</div>}</td>
                      <td><Badge tone={RUN_TONE[r.status] || 'muted'}>{RUN_LABEL[r.status] || r.status}</Badge></td>
                      <td className="num small">{r.attempt}/{r.max_attempts}</td>
                      <td className="xsmall mono">{fmt.time(r.started_at || r.created_at)}<div className="dim">{r.finished_at ? fmt.time(r.finished_at) : '—'}</div></td>
                      <td className="r num small">{r.duration_ms !== undefined && r.duration_ms !== null ? `${fmt.num(r.duration_ms / 1000, 1)}s` : '—'}</td>
                      <td className="small muted" style={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={r.error_summary || ''}>{r.error_summary || '—'}</td>
                      <td className="r" onClick={(ev) => ev.stopPropagation()}>
                        {['failed', 'partial', 'waiting', 'cancelled'].includes(r.status) && <button className="btn btn-xs btn-blue" disabled={busy === 'retry:' + r.id} onClick={() => retryRun(r)}><RotateCcw size={10} />重试</button>}
                        {['running', 'queued'].includes(r.status) && <button className="btn btn-xs btn-danger" disabled={busy === 'cancel:' + r.id} onClick={() => cancelRun(r)}><StopCircle size={10} />取消</button>}
                        {!['failed', 'partial', 'waiting', 'cancelled', 'running', 'queued'].includes(r.status) && <button className="btn btn-xs" onClick={() => openRun(r.id)}><Eye size={10} />日志</button>}
                      </td>
                    </tr>
                  ))}
                  {runItems.length === 0 && <tr><td colSpan={10} className="tbl-empty">暂无运行记录</td></tr>}
                </tbody>
              </table>
            </div>
          )}
          <div className="panel-body row between">
            <span className="note">第 {total === 0 ? 0 : offset + 1}–{Math.min(offset + limit, total)} 条，共 {total} 条</span>
            <div className="row" style={{ gap: 6 }}>
              <button className="btn btn-sm" disabled={offset <= 0} onClick={() => setOffset(Math.max(0, offset - limit))}>上一页</button>
              <button className="btn btn-sm" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>下一页</button>
            </div>
          </div>
        </Panel>
      )}

      {tab === 'backfills' && (
        <Panel pad={false} title="补数记录" subtitle="补数先做预检（交易日历、缺口、数据源可用性），确认后按缺失/强制模式逐日执行；每一步写入运行记录">
          {bfs.length === 0 ? <Empty text="暂无补数记录" height={140} /> : (
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>ID</th><th>任务</th><th>区间</th><th>模式</th><th>状态</th><th>预检摘要</th><th>结果</th><th>操作人 / 时间</th></tr></thead>
              <tbody>{bfs.map((b) => (
                <tr key={b.id}>
                  <td className="mono small">{b.id}</td><td><b className="gold mono">{b.job_key}</b></td><td className="mono small">{b.date_from} ~ {b.date_to}</td>
                  <td><Badge tone={b.mode === 'dry_run' ? 'muted' : 'blue'}>{ { dry_run: '仅预检', missing_only: '补缺失', force: '强制重跑' }[b.mode] || b.mode }</Badge></td>
                  <td><Badge tone={b.status === 'precheck_only' ? 'muted' : b.status === 'completed' ? 'green' : b.status === 'failed' ? 'red' : 'blue'}>{ { precheck_only: '仅预检', completed: '已完成', failed: '失败', partial: '部分完成' }[b.status] || b.status }</Badge></td>
                  <td className="small">待处理 {b.precheck?.to_process ?? '—'} 日 · 跳过 {b.precheck?.skipped ?? '—'} 日{b.precheck?.notes ? <div className="xsmall dim">{(b.precheck.notes || []).join('；')}</div> : null}</td>
                  <td className="small">{b.result?.processed !== undefined ? `处理 ${b.result.processed} 日` : '—'}{b.result?.failed ? ` · 失败 ${b.result.failed}` : ''}</td>
                  <td className="small">{b.created_by} · {fmt.time(b.created_at)}<div className="xsmall dim">{b.reason}</div></td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
        </Panel>
      )}

      {tab === 'sched' && (
        <div className="grid g2">
          <Panel title="调度器状态">
            <div className="col" style={{ gap: 0 }}>
              <KV label="调度器"><Badge tone={st.enabled ? 'green' : 'muted'}>{st.enabled ? '已启用' : '已关闭'}</Badge></KV>
              <KV label="自动执行策略">{st.auto_run_in_mode}</KV>
              <KV label="时区">{st.timezone}</KV>
              <KV label="最近检查">{fmt.time(st.last_check) || '—'}</KV>
              <KV label="已调度次数">{st.scheduled_runs ?? 0}</KV>
              <KV label="运行中任务">{jobs.filter((j) => j.running).length} 个</KV>
            </div>
            <div className="callout mt12 small">{st.note}</div>
          </Panel>
          <Panel title="调度与幂等规则">
            <ul className="list-plain small">
              <li>• <b>盘前</b>：J01 交易日历 → J02 盘前信息/预案快照 → J03 重点池准备。</li>
              <li>• <b>盘中</b>：行情/异动/快讯按分钟级调度（演示模式由 SSE ticker 推送增量）。</li>
              <li>• <b>收盘</b>：J12 收盘快照 → J13 策略评分 → J14 龙虎榜（临时版）→ J15 修订对账 → J16 复盘日报。</li>
              <li>• <b>周度/维护</b>：J21 自进化实验 → J22 影子评估 → 数据质量报告、缓存清理、回测重算。</li>
              <li>• <b>幂等</b>：同一 job_key + trade_date + trigger_type 的请求如已有成功/运行中运行，直接返回既有运行（deduplicated=true）；重试与强制运行生成新运行并记录 parent_run_id。</li>
              <li>• <b>重试</b>：失败/部分成功/等待可重试，尝试次数 +1，超过 max_attempts 不再自动重试；运行中/排队中可取消。</li>
              <li>• <b>演示模式</b>：调度器只计算 next_run 展示，不自动执行；如需模拟全流程点击「一键模拟今日全流程」。</li>
            </ul>
          </Panel>
        </div>
      )}

      {/* 运行详情抽屉 */}
      <Drawer open={!!runDetail} onClose={() => setRunDetail(null)} width={640}
        title={runDetail ? `${runDetail.run.job_key} ${runDetail.run.job_name} · ${runDetail.run.id}` : ''}
        subtitle={runDetail ? `${runDetail.run.trade_date} · ${RUN_LABEL[runDetail.run.status] || runDetail.run.status} · 第 ${runDetail.run.attempt}/${runDetail.run.max_attempts} 次尝试` : ''}
        footer={runDetail ? (
          <>
            {['failed', 'partial', 'waiting', 'cancelled'].includes(runDetail.run.status) && <button className="btn btn-blue" disabled={!!busy} onClick={() => retryRun(runDetail.run)}><RotateCcw size={13} />重试</button>}
            {['running', 'queued'].includes(runDetail.run.status) && <button className="btn btn-danger" disabled={!!busy} onClick={() => cancelRun(runDetail.run)}><StopCircle size={13} />取消运行</button>}
            {runDetail.run.job_key && <Link className="btn" to="/strategies/hot-stocks" onClick={() => setRunDetail(null)}>热门个股 →</Link>}
          </>
        ) : null}>
        {runDetail && (
          <div className="col" style={{ gap: 10 }}>
            <div className="row wrap" style={{ gap: 6 }}>
              <Badge tone={RUN_TONE[runDetail.run.status] || 'muted'}>{RUN_LABEL[runDetail.run.status] || runDetail.run.status}</Badge>
              <span className="badge badge-muted">触发 {runDetail.run.trigger_type}</span><span className="badge badge-muted">操作人 {runDetail.run.operator || 'system'}</span>
              {runDetail.run.idempotency_key && <span className="chip static">幂等键 {runDetail.run.idempotency_key}</span>}
            </div>
            {runDetail.run.error_summary && <div className="callout danger">{runDetail.run.error_summary}</div>}
            <div className="col" style={{ gap: 0 }}>
              <KV label="开始 / 结束">{fmt.time(runDetail.run.started_at || runDetail.run.created_at)} → {runDetail.run.finished_at ? fmt.time(runDetail.run.finished_at) : '—'}</KV>
              <KV label="耗时">{runDetail.run.duration_ms !== undefined && runDetail.run.duration_ms !== null ? `${fmt.num(runDetail.run.duration_ms / 1000, 2)} 秒` : '—'}</KV>
              <KV label="父运行">{runDetail.parent ? `${runDetail.parent.id}（${RUN_LABEL[runDetail.parent.status]}）` : '—'}</KV>
              <KV label="子运行">{(runDetail.children || []).length === 0 ? '—' : runDetail.children.map((c) => `${c.id}（${RUN_LABEL[c.status]}）`).join('、')}</KV>
              <KV label="任务说明">{runDetail.job?.description || '—'}</KV>
              <KV label="超时 / 最大重试">{runDetail.job?.timeout_s}s / {runDetail.job?.max_retries}</KV>
            </div>
            {runDetail.run.metrics && Object.keys(runDetail.run.metrics).length > 0 && (
              <div><div className="bold mb8">输出指标</div><div className="code" style={{ maxHeight: 180 }}>{JSON.stringify(runDetail.run.metrics, null, 2)}</div></div>
            )}
            <div>
              <div className="bold mb8">运行日志</div>
              {Array.isArray(runDetail.run.logs) && runDetail.run.logs.length > 0 ? (
                <div className="code">{(runDetail.run.logs || []).map((l, i) => <div key={i}>{typeof l === 'string' ? l : (l.ts ? `[${fmt.hm(l.ts)}] ` : '') + (l.message || l.msg || JSON.stringify(l))}</div>)}</div>
              ) : <div className="code">{String(runDetail.run.log_text || runDetail.run.logs || '（无日志输出）')}</div>}
            </div>
            <div className="note">同一任务重复触发默认幂等；重试会新开运行并关联父运行，便于回溯重试链。</div>
          </div>
        )}
      </Drawer>

      {/* 编辑任务 */}
      <Modal open={!!edit} onClose={() => !busy && setEdit(null)} title={edit ? `编辑任务 · ${edit.job_key} ${edit.name}` : ''} width={560}
        footer={<><button className="btn" disabled={busy === 'edit'} onClick={() => setEdit(null)}>取消</button><button className="btn btn-primary" disabled={busy === 'edit'} onClick={saveEdit}>{busy === 'edit' ? <Spinner /> : <><Save size={13} />保存</>}</button></>}>
        {edit && (
          <div className="col" style={{ gap: 10 }}>
            <div className="callout small">{edit.description}</div>
            <div className="form-grid">
              <Field label="Cron（分 时 日 月 周，Asia/Shanghai）" hint={edit.schedule_human}><input value={edit.cron} onChange={(e) => setEdit({ ...edit, cron: e.target.value })} placeholder="*/15 9-15 * * 1-5" /></Field>
              <Field label="超时时间（秒，10–3600）"><input type="number" value={edit.timeout_s} onChange={(e) => setEdit({ ...edit, timeout_s: e.target.value })} /></Field>
              <Field label="最大重试次数（0–5）"><input type="number" value={edit.max_retries} onChange={(e) => setEdit({ ...edit, max_retries: e.target.value })} /></Field>
              <Field label="启用"><Toggle checked={!!edit.enabled} onChange={(v) => setEdit({ ...edit, enabled: v })} label={edit.enabled ? '已启用' : '已停用'} /></Field>
            </div>
            <div className="note">依赖任务：{(edit.deps || []).join('、') || '无'}；修改调度只影响后续调度，不会改变已有运行记录；所有修改写入审计日志。</div>
          </div>
        )}
      </Modal>

      {/* 补数 */}
      <Modal open={bfOpen} onClose={() => !busy && setBfOpen(false)} title="补数向导（预检 → 执行）" width={580}
        footer={<><button className="btn" disabled={busy === 'bf'} onClick={() => setBfOpen(false)}>取消</button><button className="btn btn-primary" disabled={busy === 'bf'} onClick={submitBackfill}>{busy === 'bf' ? <Spinner /> : '提交'}</button></>}>
        <div className="col" style={{ gap: 10 }}>
          <div className="callout small">支持补数的任务：J05 / J06 / J08 / J14 / J16 等。先以「仅预检」查看将处理与跳过的交易日，再改为「补缺失」或「强制重跑」执行；真实模式补数会实际调用 MCP 同步（演示模式为模拟）。</div>
          <div className="form-grid">
            <Field label="任务"><select value={bf.job_key} onChange={(e) => setBf({ ...bf, job_key: e.target.value })}>{jobs.filter((j) => j.backfill_capable).map((j) => <option key={j.job_key} value={j.job_key}>{j.job_key} · {j.name}</option>)}</select></Field>
            <Field label="模式"><select value={bf.mode} onChange={(e) => setBf({ ...bf, mode: e.target.value })}><option value="dry_run">仅预检（不执行）</option><option value="missing_only">仅补缺失</option><option value="force">强制重跑</option></select></Field>
            <Field label="开始日期"><input type="date" value={bf.date_from} onChange={(e) => setBf({ ...bf, date_from: e.target.value })} /></Field>
            <Field label="结束日期"><input type="date" value={bf.date_to} onChange={(e) => setBf({ ...bf, date_to: e.target.value })} /></Field>
            <div className="full"><Field label="补数原因"><input value={bf.reason} onChange={(e) => setBf({ ...bf, reason: e.target.value })} placeholder="例如：周末补齐上周龙虎榜修订对账" /></Field></div>
          </div>
        </div>
      </Modal>
    </div>
  )
}
