import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, Database, KeyRound, Plus, RefreshCw, Save, Server, Shield, UserPlus, Users, Wrench, XCircle } from 'lucide-react'
import { api, fmt } from '../lib/api'
import { useApp } from '../App'
import { Modal, Panel, Loading, ErrorBox, Tabs, Badge, Field, Toggle, toast, Spinner, Empty, KV, VerifyBadge } from '../lib/ui'

const SCENARIOS = [
  { code: 'D0', label: '正常', desc: '正常演示增量推送（每 4 秒 tick）' },
  { code: 'D1', label: '主源降级', desc: '主源降级演练：榜单标注部分验证，不阻塞快照' },
  { code: 'D2', label: '双源中断', desc: '双源中断演练：暂停演示增量推送，保留最后有效数据' },
  { code: 'D3', label: '口径冲突', desc: '冲突隔离与修订留痕演练：冲突标的不进入排名' },
]
const ROLE_LABEL = { admin: '管理员', analyst: '研究员', viewer: '观察者' }
const DS_STATUS = { connected: ['已连接', 'v-ok'], unavailable: ['不可用', 'v-conflict'], unconfigured: ['待配置', 'v-prov'], configured: ['已配置待测试', 'v-single'], untested: ['未测试', 'v-prov'] }

export default function Settings() {
  const { meta, refreshMeta } = useApp()
  const [s, setS] = useState(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState('general')
  const [busy, setBusy] = useState('')
  const [general, setGeneral] = useState(null)
  const [validation, setValidation] = useState(null)
  const [alerts, setAlerts] = useState(null)
  const [retention, setRetention] = useState(null)
  const [notify, setNotify] = useState([])
  const [userModal, setUserModal] = useState(null)
  const [dsEdit, setDsEdit] = useState(null)
  const [audit, setAudit] = useState(null)
  const [af, setAf] = useState({ action: '', actor: '', q: '', result: '' })
  const [auditOffset, setAuditOffset] = useState(0)
  const [modeBusy, setModeBusy] = useState(false)
  const [modeMsg, setModeMsg] = useState(null)

  const apply = (d) => {
    setS(d)
    setGeneral({ ...d.general })
    const v = d.validation || {}
    setValidation({ price_abs_tol: v.price_abs_tol ?? 0.01, price_rel_tol_pct: v.price_rel_tol_pct ?? 0.05, pct_abs_tol: v.pct_abs_tol ?? 0.2, amount_rel_tol_pct: v.amount_rel_tol_pct ?? 1, freshness_s: v.freshness_s ?? 90 })
    setAlerts({ conflict_rate_pct: d.alert_thresholds?.conflict_rate_pct ?? 5, degraded_duration_min: d.alert_thresholds?.degraded_duration_min ?? 10, stale_s: d.alert_thresholds?.stale_s ?? 90, job_failure_count: d.alert_thresholds?.job_failure_count ?? 2, ai_budget_pct: d.alert_thresholds?.ai_budget_pct ?? 80 })
    setRetention({ tick_retention_days: d.retention?.tick_retention_days ?? 7, snapshot_retention_days: d.retention?.snapshot_retention_days ?? 180, audit_retention_days: d.retention?.audit_retention_days ?? 365, ai_call_retention_days: d.retention?.ai_call_retention_days ?? 90, cleanup_enabled: !!d.retention?.cleanup_enabled, archive_before_delete: d.retention?.archive_before_delete !== false, dry_run: d.retention?.dry_run !== false })
    setNotify((d.notify_channels || []).map((c) => ({ ...c, config: { ...(c.config || {}) } })))
  }
  const load = async () => {
    try { const d = await api('/settings'); apply(d); setErr('') } catch (e) { setErr(e.message) }
  }
  const loadAudit = async (off = auditOffset) => {
    const qs = new URLSearchParams({ limit: 25, offset: off })
    Object.entries(af).forEach(([k, v]) => { if (v) qs.set(k, v) })
    try { setAudit(await api('/audit-logs?' + qs.toString())) } catch (e) { toast(e.message, 'error') }
  }
  useEffect(() => { load() }, [])
  useEffect(() => { if (tab === 'audit') loadAudit(auditOffset) }, [tab, af.action, af.actor, af.result, af.q, auditOffset])

  const save = async (section, body, label) => {
    setBusy(section)
    try {
      const res = await api('/settings/' + section, { method: 'PUT', body })
      apply(res.settings); toast(`${label}已保存`, 'ok'); await refreshMeta(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  const switchMode = async (mode) => {
    setModeBusy(true); setModeMsg(null)
    try {
      const res = await api('/system/data-mode', { method: 'POST', body: { mode } })
      setModeMsg(res)
      if (res.ok) { toast(res.message || `已切换到${mode === 'live' ? '真实' : '演示'}模式`, 'ok'); await load(); await refreshMeta(true) } else { toast(res.message || '切换失败，已保持原模式', 'error'); await load() }
    } catch (e) { toast(e.message, 'error') } finally { setModeBusy(false) }
  }
  const liveSync = async () => {
    setBusy('sync')
    try {
      const res = await api('/system/live-sync', { method: 'POST' })
      setModeMsg({ ok: res.ok, message: res.message, errors: res.errors })
      toast(res.ok ? `真实数据同步成功（${res.duration_ms} ms）` : `同步失败：${(res.errors || []).join('；') || res.message}`, res.ok ? 'ok' : 'error')
      await load(); await refreshMeta(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const setScenario = async (sc) => {
    setBusy('scenario')
    try { const res = await api('/demo/scenario', { method: 'POST', body: { scenario: sc } }); toast(res.message, 'ok'); await load(); await refreshMeta(true) } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const testDs = async (ds) => {
    setBusy('ds-test:' + ds.id)
    try {
      const res = await api(`/datasources/${ds.id}/test`, { method: 'POST' })
      toast(`${ds.name}：${res.message}`.slice(0, 150), res.ok ? 'ok' : 'info')
      await load(); await refreshMeta(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const toggleDs = async (ds, enabled) => {
    setBusy('ds:' + ds.id)
    try { await api('/datasources/' + ds.id, { method: 'PUT', body: { enabled } }); toast(`${ds.name} 已${enabled ? '启用' : '停用'}`, 'ok'); await load() } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const saveDs = async () => {
    if (!dsEdit) return
    setBusy('ds-save')
    try {
      const body = { config: dsEdit.config || {} }
      if (dsEdit.token) body.token = dsEdit.token
      if (dsEdit.clear) body.clear_credential = true
      const res = await api('/datasources/' + dsEdit.id, { method: 'PUT', body })
      toast(`数据源 ${res.datasource.name} 已保存（凭证：${res.datasource.credential_mask}）`, 'ok'); setDsEdit(null); await load()
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const saveUser = async () => {
    if (!userModal) return
    setBusy('user')
    try {
      if (userModal.isNew) {
        await api('/users', { method: 'POST', body: { username: userModal.username, password: userModal.password, display_name: userModal.display_name, role: userModal.role } })
        toast(`用户 ${userModal.username} 已创建`, 'ok')
      } else {
        const body = { display_name: userModal.display_name, role: userModal.role, enabled: !!userModal.enabled }
        if (userModal.password) body.password = userModal.password
        await api('/users/' + userModal.id, { method: 'PUT', body })
        toast(`用户 ${userModal.username} 已更新`, 'ok')
      }
      setUserModal(null); await load(); await refreshMeta(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const quickUser = async (u, patch) => {
    setBusy('u:' + u.id)
    try { await api('/users/' + u.id, { method: 'PUT', body: patch }); toast(`用户 ${u.username} 已更新`, 'ok'); await load(); await refreshMeta(true) } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  if (!s && !err) return <Loading height={300} text="加载系统设置…" />
  if (!s && err) return <div className="page"><ErrorBox error={err} onRetry={load} /></div>

  const data = s.data || {}
  const sys = s.system || {}
  const mcp = s.mcp || {}
  const live = data.data_mode === 'live'

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">系统设置 <span className="badge badge-gold">仅管理员</span><span className={`badge ${live ? 'badge-green' : 'badge-blue'}`}>{live ? '真实模式' : '演示模式'}</span></div>
          <div className="page-sub">数据模式切换、数据源与凭证、用户与角色权限、通知与留存、审计日志。{s.mcp_note}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={load}><RefreshCw size={12} />刷新</button></div>
      </div>

      <Tabs tabs={[{ key: 'general', label: '基本与核验' }, { key: 'datasources', label: '数据源与模式', count: (s.datasources || []).length }, { key: 'users', label: '用户与权限', count: (s.users || []).length }, { key: 'notify', label: '通知渠道', count: notify.length }, { key: 'retention', label: '数据与留存' }, { key: 'audit', label: '审计日志' }, { key: 'about', label: '合规与关于' }]} value={tab} onChange={setTab} />

      {/* ===== 基本与核验 ===== */}
      {tab === 'general' && general && (
        <div className="col" style={{ gap: 12 }}>
          <div className="grid g2">
            <Panel title="基本设置" subtitle="保存后写入审计日志并即时生效">
              <div className="col" style={{ gap: 10 }}>
                <Field label="站点名称"><input value={general.site_name || ''} onChange={(e) => setGeneral({ ...general, site_name: e.target.value })} /></Field>
                <Field label="风险提示语（展示在策略页与 AI 输出）"><textarea rows={2} value={general.risk_disclaimer || ''} onChange={(e) => setGeneral({ ...general, risk_disclaimer: e.target.value })} style={{ fontFamily: 'inherit', fontSize: 12 }} /></Field>
                <div className="col" style={{ gap: 8 }}>
                  <Toggle checked={!!general.single_admin_mode} onChange={(v) => setGeneral({ ...general, single_admin_mode: v })} label="单管理员模式：允许管理员自审批（需显式确认并写审计，默认关闭）" />
                  <Toggle checked={!!general.allow_external_ai_in_demo} onChange={(v) => setGeneral({ ...general, allow_external_ai_in_demo: v })} label="演示模式允许访问外部 AI（默认关闭，防止意外消耗额度）" />
                  <Toggle checked={!!general.ai_cache_enabled} onChange={(v) => setGeneral({ ...general, ai_cache_enabled: v })} label="启用 AI 结果缓存（相同输入 + 提示词版本命中缓存）" />
                </div>
                <Field label="AI 全局日预算（USD，0–1000）" hint="超过后所有真实 AI 调用降级为规则模板"><input type="number" step="1" min={0} max={1000} value={general.ai_daily_budget_usd} onChange={(e) => setGeneral({ ...general, ai_daily_budget_usd: e.target.value })} /></Field>
                <button className="btn btn-primary" disabled={busy === 'general'} onClick={() => save('general', { ...general, ai_daily_budget_usd: Number(general.ai_daily_budget_usd) }, '基本设置')}>{busy === 'general' ? <Spinner /> : <Save size={13} />}保存基本设置</button>
              </div>
            </Panel>
            <div className="col" style={{ gap: 12 }}>
              <Panel title="双源核验容差" subtitle="用于交叉验证状态机；冲突不取平均、不静默覆盖，主源 A 权威">
                <div className="form-grid" style={{ gap: 8 }}>
                  <Field label="价格绝对容差（元）"><input type="number" step="0.001" value={validation.price_abs_tol} onChange={(e) => setValidation({ ...validation, price_abs_tol: e.target.value })} /></Field>
                  <Field label="价格相对容差（%）"><input type="number" step="0.01" value={validation.price_rel_tol_pct} onChange={(e) => setValidation({ ...validation, price_rel_tol_pct: e.target.value })} /></Field>
                  <Field label="涨跌幅绝对容差（pp）"><input type="number" step="0.01" value={validation.pct_abs_tol} onChange={(e) => setValidation({ ...validation, pct_abs_tol: e.target.value })} /></Field>
                  <Field label="成交额相对容差（%）"><input type="number" step="0.1" value={validation.amount_rel_tol_pct} onChange={(e) => setValidation({ ...validation, amount_rel_tol_pct: e.target.value })} /></Field>
                  <Field label="数据新鲜度阈值（秒）"><input type="number" value={validation.freshness_s} onChange={(e) => setValidation({ ...validation, freshness_s: e.target.value })} /></Field>
                  <div className="field"><span className="field-label">当前展示规则</span><div className="pill-row"><span className="badge badge-muted">价格 {s.validation?.field_rules?.price}</span><span className="badge badge-muted">涨跌幅 {s.validation?.field_rules?.pct_chg}</span><span className="badge badge-muted">成交额 {s.validation?.field_rules?.amount}</span></div></div>
                </div>
                <button className="btn btn-primary mt12" disabled={busy === 'validation'} onClick={() => save('validation', validation, '核验容差')}>{busy === 'validation' ? <Spinner /> : <Save size={13} />}保存核验容差</button>
              </Panel>
              <Panel title="告警阈值">
                <div className="form-grid" style={{ gap: 8 }}>
                  <Field label="冲突率告警（%）"><input type="number" value={alerts.conflict_rate_pct} onChange={(e) => setAlerts({ ...alerts, conflict_rate_pct: e.target.value })} /></Field>
                  <Field label="降级持续告警（分钟）"><input type="number" value={alerts.degraded_duration_min} onChange={(e) => setAlerts({ ...alerts, degraded_duration_min: e.target.value })} /></Field>
                  <Field label="数据过期阈值（秒）"><input type="number" value={alerts.stale_s} onChange={(e) => setAlerts({ ...alerts, stale_s: e.target.value })} /></Field>
                  <Field label="任务连续失败告警（次）"><input type="number" value={alerts.job_failure_count} onChange={(e) => setAlerts({ ...alerts, job_failure_count: e.target.value })} /></Field>
                  <Field label="AI 预算告警（%）"><input type="number" value={alerts.ai_budget_pct} onChange={(e) => setAlerts({ ...alerts, ai_budget_pct: e.target.value })} /></Field>
                </div>
                <button className="btn btn-primary mt12" disabled={busy === 'alert_thresholds'} onClick={() => save('alert_thresholds', alerts, '告警阈值')}>{busy === 'alert_thresholds' ? <Spinner /> : <Save size={13} />}保存告警阈值</button>
              </Panel>
            </div>
          </div>
        </div>
      )}

      {/* ===== 数据源与模式 ===== */}
      {tab === 'datasources' && (
        <div className="col" style={{ gap: 12 }}>
          <div className="grid g-2-1">
            <Panel title="数据模式切换（演示 ↔ 真实）" subtitle="真实模式必须先同步成功才切换；失败自动保持演示模式，不影响使用">
              <div className="col" style={{ gap: 10 }}>
                <div className="row wrap" style={{ gap: 8 }}>
                  <button className={`btn ${!live ? 'btn-primary' : ''}`} disabled={modeBusy || !live} onClick={() => switchMode('demo')}>演示模式（零凭证离线）</button>
                  <button className={`btn ${live ? 'btn-primary' : 'btn-blue'}`} disabled={modeBusy || live} onClick={() => switchMode('live')}>{modeBusy ? <Spinner size={12} /> : <Database size={13} />}真实模式（MCP + 腾讯公开行情）</button>
                  {live && <button className="btn btn-blue" disabled={busy === 'sync'} onClick={liveSync}>{busy === 'sync' ? <Spinner size={12} /> : <RefreshCw size={12} />}立即重新同步真实数据</button>}
                </div>
                <div className={`callout ${live ? 'ok' : 'info'} small`}>
                  当前模式：<b>{live ? '真实模式' : '演示模式'}</b> · 交易日 {data.trade_date} · 同步时间 {fmt.time(sys.live_last_sync?.at || meta?.as_of)}。
                  {live ? ' 真实模式指数/自选/涨停池 = MCP + 腾讯双源核验；板块、龙虎榜 = MCP 单源（已标注）；策略信号/回测/进化为演示数据保留。' : ' 演示模式提供完整策略评分、回测、进化与 40 只合成股票演示数据；真实数据保留在隔离 live 数据集。'}
                </div>
                {modeMsg && <div className={`callout ${modeMsg.ok ? 'ok' : 'danger'} small`}>{modeMsg.message}{modeMsg.errors?.length > 0 && <div className="mt8">错误：{modeMsg.errors.join('；')}</div>}</div>}
                {live && sys.live_stats && (
                  <div className="tbl-wrap"><table className="tbl compact">
                    <thead><tr><th>真实同步统计（{sys.live_stats.trade_date}）</th><th className="r">涨停</th><th className="r">跌停</th><th className="r">炸板</th><th className="r">炸板率</th><th className="r">最高板</th><th className="r">龙虎榜</th><th className="r">指数均值</th></tr></thead>
                    <tbody><tr><td>全市场 / MCP + 腾讯</td><td className="r num">{sys.live_stats.limit_up}</td><td className="r num">{sys.live_stats.limit_down}</td><td className="r num">{sys.live_stats.broken}</td><td className="r num">{fmt.num(sys.live_stats.broken_rate, 1)}%</td><td className="r num">{sys.live_stats.max_board}</td><td className="r num">{sys.live_stats.lhb_count}</td><td className={`r num ${fmt.pctClass(sys.live_stats.avg_index_pct)}`}>{fmt.pct(sys.live_stats.avg_index_pct)}</td></tr></tbody>
                  </table></div>
                )}
                <div className="note">真实同步流程：交易日历校验 → MCP 指数日线（上证/深证/创业板/科创50/沪深300/中证1000）与腾讯实时快照双源验证 → MCP 板块（dc_index 行业 5 + 概念 3 + 弱势行业 2）与成分映射 → MCP 涨停/炸板/跌停池（limit_list_d）并与腾讯逐只验证 → MCP 龙虎榜（top_list，单源）→ 12 只自选股日线 + 每日指标（daily/daily_basic）+ 腾讯实时验证 → 写入 live 隔离数据集。资讯（news）无权限标注待配置。</div>
              </div>
            </Panel>
            <Panel title="演示演练场景" subtitle="用于演练降级、双源中断与冲突隔离（演示模式）">
              <div className="col" style={{ gap: 6 }}>
                {SCENARIOS.map((sc) => {
                  const active = data.demo_scenario === sc.code
                  return (
                    <button key={sc.code} className={`chain-card ${active ? 'active' : ''}`} style={{ textAlign: 'left', padding: '8px 10px' }} disabled={busy === 'scenario'} onClick={() => setScenario(sc.code)}>
                      <div className="between"><span className="bold">{sc.code} · {sc.label}</span>{active && <Badge tone="gold">当前</Badge>}</div>
                      <div className="note" style={{ marginTop: 2 }}>{sc.desc}</div>
                    </button>
                  )
                })}
                <div className="note mt8">D2 会暂停演示增量推送（可通过恢复 D0 重新开启）。当前增量：{data.demo_ticker_enabled ? '开启' : '暂停'} · tick 间隔 {data.demo_tick_seconds}s · tick #{data.demo_tick} · 种子 {data.demo_seed}</div>
              </div>
            </Panel>
          </div>

          <Panel pad={false} title={`数据源与凭证（${(s.datasources || []).length}）`} subtitle="真实源按优先级：Tushare MCP（首选）→ 腾讯公开行情 → 东方财富（当前网络不可用，保留适配器）→ Tushare REST 回退（待配置令牌）→ 演示引擎">
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>数据源</th><th>适配器 / 角色</th><th className="r">优先级</th><th>启用</th><th>状态</th><th>凭证（脱敏）</th><th>能力</th><th>最近成功 / 测试</th><th className="r">操作</th></tr></thead>
              <tbody>
                {(s.datasources || []).map((ds) => {
                  const [stLabel, stCls] = DS_STATUS[ds.status] || [ds.status, 'v-single']
                  return (
                    <tr key={ds.id}>
                      <td><div className="name-cell"><span className="bold">{ds.name}</span><small>{ds.id}</small></div></td>
                      <td><div className="small">{ds.adapter}</div><div className="xsmall dim">角色 { {primary: '主源', secondary: '辅源', fallback: '回退源', demo: '演示源'}[ds.role] || ds.role }</div></td>
                      <td className="r num">{ds.priority}</td>
                      <td><Toggle checked={!!ds.enabled} disabled={busy === 'ds:' + ds.id} onChange={(v) => toggleDs(ds, v)} /></td>
                      <td><span className={`vbadge ${stCls}`}>{stLabel}</span>{ds.last_error && <div className="xsmall" style={{ color: '#f3cd8c', maxWidth: 200 }} title={ds.last_error}>{String(ds.last_error).slice(0, 60)}…</div>}</td>
                      <td><span className="mono small">{ds.id === 'tushare_mcp' ? (s.mcp_token_masked || '未配置') : (ds.credential_mask || '无需凭证')}</span><div className="xsmall dim">来源 {ds.credential_source}</div></td>
                      <td className="xsmall muted" style={{ maxWidth: 220 }}>{Object.keys(ds.capabilities || {}).join('、')}</td>
                      <td className="xsmall mono">{fmt.time(ds.last_success_at) || '—'}<div className="dim">测 {fmt.time(ds.last_test_at) || '—'} · {ds.latency_ms ?? '—'}ms</div></td>
                      <td className="r"><div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                        <button className="btn btn-xs btn-blue" disabled={busy === 'ds-test:' + ds.id} onClick={() => testDs(ds)}>{busy === 'ds-test:' + ds.id ? <Spinner size={10} /> : <Wrench size={10} />}测试</button>
                        <button className="btn btn-xs" onClick={() => setDsEdit({ ...ds, token: '', clear: false, config: { ...(ds.config || {}) } })}>配置</button>
                      </div></td>
                    </tr>
                  )
                })}
              </tbody>
            </table></div>
            <div className="panel-body note">令牌与密钥只从本地 .env 或加密存储读取：MCP 令牌只能通过 .env（TUSHARE_MCP_URL / TUSHARE_MCP_TOKEN）配置，界面不可写入；Tushare REST 回退令牌可在「配置」中提交，保存后加密存储且只显示末四位；腾讯公开行情、内置演示引擎无需凭证。界面与接口从不返回明文或密文。</div>
          </Panel>
        </div>
      )}

      {/* ===== 用户与权限 ===== */}
      {tab === 'users' && (
        <div className="col" style={{ gap: 12 }}>
          <Panel pad={false} title={`用户账号（${(s.users || []).length}）`} subtitle="至少保留一个启用中的管理员；不能停用当前登录账号；重置密码至少 6 位"
            extra={<button className="btn btn-sm btn-primary" onClick={() => setUserModal({ isNew: true, username: '', display_name: '', password: '', role: 'viewer' })}><UserPlus size={12} />新增用户</button>}>
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>用户</th><th>角色</th><th>状态</th><th>最近登录</th><th>创建时间</th><th className="r">操作</th></tr></thead>
              <tbody>
                {(s.users || []).map((u) => (
                  <tr key={u.id}>
                    <td><div className="name-cell"><span className="bold">{u.display_name} {u.username === meta?.user?.username && <Badge tone="gold">当前账号</Badge>}</span><small>{u.username}</small></div></td>
                    <td><select value={u.role} disabled={busy === 'u:' + u.id} onChange={(e) => quickUser(u, { role: e.target.value })} style={{ width: 110 }}>{Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></td>
                    <td><Toggle checked={!!u.enabled} disabled={busy === 'u:' + u.id} onChange={(v) => quickUser(u, { enabled: v })} label={u.enabled ? '启用' : '停用'} /></td>
                    <td className="small">{fmt.time(u.last_login) || '—'}</td>
                    <td className="small">{fmt.time(u.created_at)}</td>
                    <td className="r"><button className="btn btn-xs" onClick={() => setUserModal({ ...u, isNew: false, password: '' })}><KeyRound size={10} />编辑 / 重置密码</button></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          </Panel>
          <Panel title="角色与权限矩阵" subtitle="后端每个写接口强制校验权限；前端仅做菜单可见性提示（不构成安全边界）">
            <div className="tbl-wrap"><table className="tbl compact">
              <thead><tr><th>权限</th>{s.roles.map((r) => <th key={r.key} className="c">{r.label}</th>)}</tr></thead>
              <tbody>
                {[...new Set(s.roles.flatMap((r) => r.permissions || []))].sort().map((perm) => (
                  <tr key={perm}><td className="mono small">{perm}</td>{s.roles.map((r) => <td key={r.key} className="c">{(r.permissions || []).includes(perm) ? <CheckCircle2 size={13} color="#2bb673" /> : <span className="dim">—</span>}</td>)}</tr>
                ))}
              </tbody>
            </table></div>
          </Panel>
        </div>
      )}

      {/* ===== 通知渠道 ===== */}
      {tab === 'notify' && (
        <Panel title="通知渠道" subtitle="站内通知始终启用；外部渠道（Webhook / 邮件）MVP 仅保存配置并生成站内通知，真实外部投递待配置">
          <div className="col" style={{ gap: 10 }}>
            {notify.map((c, idx) => (
              <div key={c.id} className="chain-card" style={{ cursor: 'default' }}>
                <div className="between wrap">
                  <div className="row" style={{ gap: 8 }}><b>{c.name}</b><Badge tone="muted">{ { inapp: '站内', webhook: 'Webhook', email: '邮件' }[c.id] || c.type }</Badge>{c.delivery_note && <span className="note">{c.delivery_note}</span>}</div>
                  <Toggle checked={!!c.enabled} disabled={c.id === 'inapp'} onChange={(v) => setNotify((ns) => ns.map((x, i) => i === idx ? { ...x, enabled: v } : x))} label={c.id === 'inapp' ? '始终启用' : (c.enabled ? '启用' : '停用')} />
                </div>
                {c.id === 'webhook' && (
                  <div className="form-grid mt8" style={{ gap: 8 }}>
                    <Field label={`Webhook 地址（当前：${c.mask || '未配置'}；输入将脱敏保存）`}><input value={c.config?.url || ''} placeholder="https://example.com/hook（含 token 时保存后仅显示掩码）" onChange={(e) => setNotify((ns) => ns.map((x, i) => i === idx ? { ...x, config: { ...x.config, url: e.target.value } } : x))} /></Field>
                  </div>
                )}
                {c.id === 'email' && (
                  <div className="form-grid mt8" style={{ gap: 8 }}>
                    <Field label={`SMTP 主机（当前：${c.mask || '未配置'}）`}><input value={c.config?.smtp_host || ''} placeholder="smtp.example.com" onChange={(e) => setNotify((ns) => ns.map((x, i) => i === idx ? { ...x, config: { ...x.config, smtp_host: e.target.value } } : x))} /></Field>
                    <Field label="收件人"><input value={c.config?.to || ''} placeholder="ops@example.com" onChange={(e) => setNotify((ns) => ns.map((x, i) => i === idx ? { ...x, config: { ...x.config, to: e.target.value } } : x))} /></Field>
                  </div>
                )}
              </div>
            ))}
            <button className="btn btn-primary" disabled={busy === 'notify'} onClick={() => save('notify', { channels: notify.map((c) => ({ id: c.id, enabled: c.enabled, config: c.config || {} })) }, '通知渠道')}>{busy === 'notify' ? <Spinner /> : <Save size={13} />}保存通知渠道</button>
            <div className="note">Webhook 地址中的 token/密钥不会回显：保存后仅返回脱敏地址；启用 Webhook 前必须填写地址。外部渠道真实投递需要接入 SMTP/Webhook 发送器，当前版本生成站内通知作为兜底。</div>
          </div>
        </Panel>
      )}

      {/* ===== 留存 ===== */}
      {tab === 'retention' && retention && (
        <div className="grid g2">
          <Panel title="数据与留存策略" subtitle="清理任务为幂等批处理；默认 dry_run 仅统计不删除">
            <div className="form-grid">
              <Field label="行情 tick 留存（天）"><input type="number" value={retention.tick_retention_days} onChange={(e) => setRetention({ ...retention, tick_retention_days: e.target.value })} /></Field>
              <Field label="快照留存（天）"><input type="number" value={retention.snapshot_retention_days} onChange={(e) => setRetention({ ...retention, snapshot_retention_days: e.target.value })} /></Field>
              <Field label="审计日志留存（天）"><input type="number" value={retention.audit_retention_days} onChange={(e) => setRetention({ ...retention, audit_retention_days: e.target.value })} /></Field>
              <Field label="AI 调用记录留存（天）"><input type="number" value={retention.ai_call_retention_days} onChange={(e) => setRetention({ ...retention, ai_call_retention_days: e.target.value })} /></Field>
              <div className="full col" style={{ gap: 8 }}>
                <Toggle checked={!!retention.cleanup_enabled} onChange={(v) => setRetention({ ...retention, cleanup_enabled: v })} label={retention.cleanup_enabled ? '启用定期清理' : '关闭定期清理'} />
                <Toggle checked={!!retention.archive_before_delete} onChange={(v) => setRetention({ ...retention, archive_before_delete: v })} label="删除前归档（原始快照与回测结果不可逆删除）" />
                <Toggle checked={!!retention.dry_run} onChange={(v) => setRetention({ ...retention, dry_run: v })} label="Dry-run 模式（仅统计候选删除量，不实际删除）" />
              </div>
            </div>
            <button className="btn btn-primary mt12" disabled={busy === 'retention'} onClick={() => save('retention', retention, '留存策略')}>{busy === 'retention' ? <Spinner /> : <Save size={13} />}保存留存策略</button>
          </Panel>
          <Panel title="数据边界与安全说明">
            <ul className="list-plain small">
              <li>• 原始口径不可变：回测记录、策略版本、因果链复核、任务运行与审计日志永不静默覆盖。</li>
              <li>• 当前存储为 SQLite（data_live/ashare.db），模型层仅使用 SQLAlchemy 通用类型，设置 DATABASE_URL 即可切换 PostgreSQL。</li>
              <li>• 演示数据（demo）与真实数据（live）按 data_mode 严格隔离，绝不混用；切回演示模式不会删除真实数据。</li>
              <li>• AI 输入输出仅保留预览（截断），提示词版本化并留审计；密钥加密存储（Fernet）或仅存于 .env。</li>
              <li>• 详细边界见「合规与关于」页签与 README。</li>
            </ul>
          </Panel>
        </div>
      )}

      {/* ===== 审计 ===== */}
      {tab === 'audit' && (
        <Panel pad={false} title="审计日志" subtitle="所有关键写操作（登录、审批、启用、回滚、规则修改、AI 配置、用户、数据源、模式切换）均记录 before/after">
          <div className="panel-body row wrap" style={{ gap: 8 }}>
            <select value={af.action} onChange={(e) => { setAf({ ...af, action: e.target.value }); setAuditOffset(0) }} style={{ width: 170 }}><option value="">全部动作</option>{(audit?.actions || []).map((a) => <option key={a} value={a}>{a}</option>)}</select>
            <select value={af.result} onChange={(e) => { setAf({ ...af, result: e.target.value }); setAuditOffset(0) }} style={{ width: 110 }}><option value="">全部结果</option><option value="ok">成功</option><option value="failed">失败</option></select>
            <input className="search-inline" placeholder="操作人" value={af.actor} onChange={(e) => { setAf({ ...af, actor: e.target.value }); setAuditOffset(0) }} />
            <input className="search-inline" placeholder="动作 / 对象 / 目标 ID" value={af.q} onChange={(e) => { setAf({ ...af, q: e.target.value }); setAuditOffset(0) }} />
            <button className="btn btn-sm" onClick={() => loadAudit(auditOffset)}><RefreshCw size={12} />刷新</button>
          </div>
          {!audit ? <Loading /> : (
            <>
              <div className="tbl-wrap" style={{ maxHeight: 540 }}><table className="tbl">
                <thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th><th>结果</th><th>变更摘要（before → after）</th></tr></thead>
                <tbody>
                  {(audit.items || []).map((a) => (
                    <tr key={a.id}>
                      <td className="mono xsmall">{fmt.time(a.ts)}</td>
                      <td className="small">{a.actor}<span className="dim"> · {ROLE_LABEL[a.role] || a.role}</span></td>
                      <td><span className="badge badge-muted mono">{a.action}</span></td>
                      <td className="small">{a.target_type}<div className="xsmall mono dim">{a.target_id}</div></td>
                      <td><Badge tone={a.result === 'failed' ? 'red' : 'green'}>{a.result === 'failed' ? '失败' : '成功'}</Badge></td>
                      <td className="xsmall mono muted" style={{ maxWidth: 420, whiteSpace: 'normal', wordBreak: 'break-word' }}>{Object.keys(a.before || {}).length || Object.keys(a.after || {}).length ? `${JSON.stringify(a.before || {}).slice(0, 120)} → ${JSON.stringify(a.after || {}).slice(0, 180)}` : '—'}</td>
                    </tr>
                  ))}
                  {(audit.items || []).length === 0 && <tr><td colSpan={6} className="tbl-empty">没有符合条件的审计记录</td></tr>}
                </tbody>
              </table></div>
              <div className="panel-body row between">
                <span className="note">第 {audit.total === 0 ? 0 : audit.offset + 1}–{Math.min(audit.offset + audit.limit, audit.total)} 条，共 {audit.total} 条</span>
                <div className="row" style={{ gap: 6 }}>
                  <button className="btn btn-sm" disabled={auditOffset <= 0} onClick={() => setAuditOffset(Math.max(0, auditOffset - 25))}>上一页</button>
                  <button className="btn btn-sm" disabled={auditOffset + 25 >= audit.total} onClick={() => setAuditOffset(auditOffset + 25)}>下一页</button>
                </div>
              </div>
            </>
          )}
        </Panel>
      )}

      {/* ===== 关于 ===== */}
      {tab === 'about' && (
        <div className="grid g2">
          <Panel title="关于系统">
            <div className="col" style={{ gap: 0 }}>
              <KV label="系统名称">{s.about?.name}</KV>
              <KV label="版本">{s.about?.version || sys.version}</KV>
              <KV label="简介">{s.about?.description}</KV>
              <KV label="业务边界">{s.about?.boundary}</KV>
              <KV label="运行环境">{sys.environment} · {sys.timezone} · 数据库：{sys.database}</KV>
              <KV label="启动时间">{fmt.time(sys.started_at)}</KV>
              <KV label="MCP 通道">{mcp.connected ? `已连接（${mcp.tool_count} 工具 · ${mcp.transport}）` : '不可用 / 未连接（自动降级演示数据）'}；令牌 {s.mcp_token_masked || '未配置'}</KV>
              <KV label="AI 总开关">{sys.ai_enabled ? '启用' : '停用'} · 演示允许外网 {sys.env_allow_external_ai ? '是' : '否'}</KV>
              <KV label="调度器">{sys.scheduler_enabled ? '启用' : '停用'} · 最近检查 {fmt.time(sys.scheduler_last_check) || '—'}</KV>
            </div>
          </Panel>
          <Panel title="风险提示与合规边界">
            <div className="callout warn small" style={{ lineHeight: 1.8 }}>{s.about?.disclaimer}</div>
            <ul className="list-plain small mt12">
              <li>• 本系统是投研决策支持与复盘工具，<b>不接入券商、不下单、不做自动交易</b>，不承诺任何收益。</li>
              <li>• 所有「热门个股」「评分」「置信度」「证据链」「因果链」均为基于公开数据的量化与文本分析结果，<b>不构成投资建议</b>。</li>
              <li>• 真实模式优先使用 Tushare 官方 MCP 授权接口，遵守服务条款与限频；公开源仅用于交叉验证。</li>
              <li>• 演示模式全部为合成数据（随机种子固定、可复现），仅用于功能演示与流程验证。</li>
              <li>• AI 仅做抽取、归因候选、摘要与解释，不参与确定性数值计算；无密钥/不可用时自动降级，核心行情与告警仍可用。</li>
              <li>• 密钥与令牌：加密存储或仅存于本地 .env，前端/日志/README/接口均脱敏展示，绝不回显。</li>
            </ul>
          </Panel>
        </div>
      )}

      {/* 用户弹窗 */}
      <Modal open={!!userModal} onClose={() => !busy && setUserModal(null)} title={userModal ? (userModal.isNew ? '新增用户' : `编辑用户 · ${userModal.username}`) : ''}
        footer={<><button className="btn" disabled={busy === 'user'} onClick={() => setUserModal(null)}>取消</button><button className="btn btn-primary" disabled={busy === 'user'} onClick={saveUser}>{busy === 'user' ? <Spinner /> : <Save size={13} />}保存</button></>}>
        {userModal && (
          <div className="col" style={{ gap: 10 }}>
            <div className="form-grid">
              {userModal.isNew && <Field label="用户名（3–24 位字母/数字/下划线）"><input value={userModal.username} onChange={(e) => setUserModal({ ...userModal, username: e.target.value })} /></Field>}
              <Field label="显示名称"><input value={userModal.display_name || ''} onChange={(e) => setUserModal({ ...userModal, display_name: e.target.value })} /></Field>
              <Field label="角色"><select value={userModal.role} onChange={(e) => setUserModal({ ...userModal, role: e.target.value })}>{Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
              <Field label={userModal.isNew ? '初始密码（至少 6 位）' : '重置密码（留空不修改）'}><input type="password" autoComplete="new-password" value={userModal.password || ''} onChange={(e) => setUserModal({ ...userModal, password: e.target.value })} /></Field>
              {!userModal.isNew && <Field label="状态"><Toggle checked={!!userModal.enabled} onChange={(v) => setUserModal({ ...userModal, enabled: v })} label={userModal.enabled ? '启用' : '停用'} /></Field>}
            </div>
            <div className="note">管理员可管理用户、AI 配置与系统设置；研究员可创建实验、运行回测、复核因果链与触发任务；观察者只读（可加自选/确认异动）。至少保留一个启用中的管理员，且不能停用当前登录账号。</div>
          </div>
        )}
      </Modal>

      {/* 数据源配置弹窗 */}
      <Modal open={!!dsEdit} onClose={() => !busy && setDsEdit(null)} title={dsEdit ? `配置数据源 · ${dsEdit.name}` : ''} width={580}
        footer={<><button className="btn" disabled={busy === 'ds-save'} onClick={() => setDsEdit(null)}>取消</button><button className="btn btn-primary" disabled={busy === 'ds-save'} onClick={saveDs}>{busy === 'ds-save' ? <Spinner /> : <Save size={13} />}保存配置</button></>}>
        {dsEdit && (
          <div className="col" style={{ gap: 10 }}>
            <div className={`callout ${dsEdit.id === 'tushare_mcp' ? 'info' : 'warn'} small`}>
              {dsEdit.id === 'tushare_mcp' ? 'MCP 令牌只能通过本地 .env 的 TUSHARE_MCP_URL / TUSHARE_MCP_TOKEN 配置（含 token 的完整 URL），不能通过界面写入；这里只允许调整启用状态与优先级等非敏感配置。' : dsEdit.adapter === 'rest' ? 'Tushare REST 为回退通道（MCP 不可用时使用）。令牌写入后加密存储、只显示末四位（当前：' + dsEdit.credential_mask + '）。' : '该数据源无需凭证；可调整超时、限频等非敏感配置。'}
            </div>
            {dsEdit.adapter === 'rest' && (
              <>
                <Field label={`Tushare Token ${dsEdit.credential_configured ? '（留空不修改，当前 ' + dsEdit.credential_mask + '）' : '（未配置）'}`} hint="写后不回显">
                  <input type="password" autoComplete="new-password" value={dsEdit.token || ''} onChange={(e) => setDsEdit({ ...dsEdit, token: e.target.value })} placeholder="在 tushare.pro 获取的 token" />
                </Field>
                {dsEdit.credential_configured && <label className="row small muted" style={{ cursor: 'pointer' }}><input type="checkbox" checked={!!dsEdit.clear} onChange={(e) => setDsEdit({ ...dsEdit, clear: e.target.checked })} style={{ width: 'auto' }} />清除已保存令牌</label>}
              </>
            )}
            <Field label="非敏感配置（JSON）"><textarea rows={4} value={JSON.stringify(dsEdit.config || {}, null, 2)} onChange={(e) => { try { setDsEdit({ ...dsEdit, config: JSON.parse(e.target.value) }) } catch (err) { /* 忽略非法 JSON 输入 */ } }} /></Field>
            <div className="note">URL / token / api_key / secret 字段不能通过配置写入；MCP 的完整地址与令牌仅存于 .env。保存后可在列表中点击「测试」验证连通性。</div>
          </div>
        )}
      </Modal>
    </div>
  )
}
