import React, { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Activity, AlertTriangle, CheckCircle2, Database, Edit3, FileText, FlaskConical, KeyRound, Play, PlugZap, Plus, RefreshCw,
  Rocket, RotateCcw, Save, Server, ShieldCheck, Sparkles, TestTube2, Wrench, XCircle,
} from 'lucide-react'
import { api, fmt } from '../lib/api'
import { useApp } from '../App'
import { Drawer, Modal, Panel, Loading, ErrorBox, Tabs, Badge, Field, Toggle, toast, Spinner, Empty, KV, ScoreBar } from '../lib/ui'

const TASK_LABEL = { 'ai.news_classify': '新闻去重分类与事实提取', 'ai.causal_extract': '因果链抽取', 'ai.strategy_explain': '热门个股解释', 'ai.daily_brief': '复盘日报', 'ai.evolve_hypothesis': '进化假设' }
const PROMPT_STATUS = { draft: ['草稿', 'v-prov'], published: ['已发布', 'v-ok'], retired: ['已归档', 'v-stale'], rejected: ['已驳回', 'v-conflict'] }
const CALL_STATUS = { ok: ['成功', 'v-ok'], ok_mock: ['Mock 成功', 'v-single'], degraded: ['已降级', 'v-prov'], failed: ['失败', 'v-conflict'], budget_exceeded: ['预算超限', 'v-conflict'], unauthorized: ['鉴权失败', 'v-conflict'], timeout: ['超时', 'v-prov'], invalid_output: ['输出无效', 'v-prov'], cached: ['缓存命中', 'v-single'] }
const DEFAULT_ARGS = {
  index_daily: { ts_code: '000001.SH', start_date: '20261218', end_date: '20261222' },
  daily: { ts_code: '600519.SH', start_date: '20261218', end_date: '20261222' },
  daily_basic: { ts_code: '600519.SH', start_date: '20261218', end_date: '20261222' },
  limit_list_d: { trade_date: '20261222', limit_type: 'U' },
  limit_step: { trade_date: '20261222' },
  top_list: { trade_date: '20261222' },
  top_inst: { trade_date: '20261222' },
  dc_index: { trade_date: '20261222', idx_type: '行业板块' },
  dc_member: { ts_code: 'BK1001', trade_date: '20261222' },
  trade_cal: { exchange: 'SSE', start_date: '20261201', end_date: '20261222' },
  stock_basic: { exchange: 'SSE', list_status: 'L' },
  stk_limit: { trade_date: '20261222' },
  moneyflow: { ts_code: '600519.SH', start_date: '20261218', end_date: '20261222' },
}

function jsonPreview(v) {
  if (v === null || v === undefined) return ''
  if (typeof v === 'string') return v
  try { return JSON.stringify(v, null, 2) } catch (e) { return String(v) }
}

export default function AIConfig() {
  const { refreshMeta } = useApp()
  const [ov, setOv] = useState(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState('mcp')
  const [busy, setBusy] = useState('')
  const [toolQ, setToolQ] = useState('')
  const [callTool, setCallTool] = useState('index_daily')
  const [callArgs, setCallArgs] = useState(() => JSON.stringify(DEFAULT_ARGS.index_daily, null, 2))
  const [callRes, setCallRes] = useState(null)
  const [provEdit, setProvEdit] = useState(null)
  const [routes, setRoutes] = useState([])
  const [promptFilter, setPromptFilter] = useState('')
  const [promptDrawer, setPromptDrawer] = useState(null)
  const [promptEdit, setPromptEdit] = useState(null)
  const [promptNew, setPromptNew] = useState(false)
  const [promptForm, setPromptForm] = useState({ task: 'ai.causal_extract', system_prompt: '', user_template: '', changelog: '' })
  const [testScenario, setTestScenario] = useState('normal')
  const [calls, setCalls] = useState(null)
  const [cf, setCf] = useState({ task: '', status: '', degraded: '', q: '' })
  const [callsOffset, setCallsOffset] = useState(0)
  const [callDetail, setCallDetail] = useState(null)
  const [mockTask, setMockTask] = useState('ai.causal_extract')
  const [mockScenario, setMockScenario] = useState('normal')
  const [mockRes, setMockRes] = useState(null)

  const load = async (silent = false) => {
    try {
      const d = await api('/ai/overview')
      setOv(d)
      setRoutes(d.routes || [])
      setErr('')
      if (!silent) { setPromptFilter((f) => f || d.prompts?.[0]?.task || 'ai.causal_extract') }
    } catch (e) { setErr(e.message) }
  }
  const loadCalls = async (off = callsOffset) => {
    const qs = new URLSearchParams({ limit: 25, offset: off })
    Object.entries(cf).forEach(([k, v]) => { if (v) qs.set(k, v) })
    try { setCalls(await api('/ai/calls?' + qs.toString())) } catch (e) { toast(e.message, 'error') }
  }
  useEffect(() => { load() }, [])
  useEffect(() => { if (tab === 'calls') loadCalls(callsOffset) }, [tab, cf.task, cf.status, cf.degraded, cf.q, callsOffset])

  const act = async (key, fn, okMsg) => {
    setBusy(key)
    try { const res = await fn(); if (okMsg) toast(typeof okMsg === 'function' ? okMsg(res) : okMsg, 'ok'); return res } catch (e) { toast(e.message, 'error'); return null } finally { setBusy('') }
  }

  const testMcp = () => act('mcp-test', async () => {
    const res = await api('/ai/mcp/test', { method: 'POST' })
    await load(true)
    if (!res.ok) toast(res.error || 'MCP 不可用', 'error')
    return res
  }, (res) => res.ok ? `MCP 连接成功：${res.status?.tool_count} 个工具` : 'MCP 连接失败（已保持降级）')

  const runTool = async () => {
    let args
    try { args = JSON.parse(callArgs || '{}') } catch (e) { toast('参数不是合法 JSON', 'error'); return }
    setCallRes(null)
    const res = await act('mcp-call', () => api('/ai/mcp/call', { method: 'POST', body: { tool: callTool, arguments: args } }))
    if (res) { setCallRes(res); await load(true); if (!res.ok) toast(res.error || res.message || '工具调用失败', 'error') }
  }
  const pickTool = (t) => {
    setCallTool(t); setCallRes(null)
    setCallArgs(JSON.stringify(DEFAULT_ARGS[t] || {}, null, 2))
  }

  const openProv = (p) => setProvEdit(p ? { ...p, api_key: '', clear_key: false, modelsText: (p.models || []).join(', ') } : { id: '', name: '', provider_type: 'openai_compatible', base_url: 'https://api.openai.com/v1', default_model: 'gpt-4o-mini', modelsText: '', timeout_s: 20, max_tokens: 1200, temperature: 0.2, daily_budget: 5, priority: 20, enabled: true, api_key: '', clear_key: false, isNew: true })
  const saveProv = async () => {
    if (!provEdit) return
    const body = { name: provEdit.name, base_url: provEdit.base_url, default_model: provEdit.default_model, models: provEdit.modelsText, timeout_s: Number(provEdit.timeout_s), max_tokens: Number(provEdit.max_tokens), temperature: Number(provEdit.temperature), daily_budget: Number(provEdit.daily_budget), priority: Number(provEdit.priority), enabled: !!provEdit.enabled }
    if (provEdit.api_key) body.api_key = provEdit.api_key
    if (!provEdit.isNew && provEdit.clear_key) body.clear_key = true
    if (provEdit.isNew) { body.id = provEdit.id; body.provider_type = provEdit.provider_type; body.provider_type = 'openai_compatible'; body.provider_type = provEdit.provider_type }
    setBusy('prov-save')
    try {
      const res = provEdit.isNew ? await api('/ai/providers', { method: 'POST', body }) : await api('/ai/providers/' + provEdit.id, { method: 'PUT', body })
      toast(`提供方 ${res.provider.id} 已保存（密钥：${res.provider.key_mask}）`, 'ok')
      setProvEdit(null); await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const testProv = async (p) => {
    setBusy('prov-test:' + p.id)
    try {
      const res = await api(`/ai/providers/${p.id}/test`, { method: 'POST' })
      toast(`${p.id} 测试${res.ok ? '成功' : '失败'}：${res.result?.mode || ''} ${res.result?.message || res.result?.error || ''}`.slice(0, 120), res.ok ? 'ok' : 'info')
      await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  const setRouteField = (task, key, val) => setRoutes((rs) => rs.map((r) => r.task === task ? { ...r, [key]: val } : r))
  const saveRoute = async (r) => {
    setBusy('route:' + r.task)
    try {
      const res = await api('/ai/routes/' + r.task, { method: 'PUT', body: { primary_provider_id: r.primary_provider_id, primary_model: r.primary_model, backup_provider_id: r.backup_provider_id, backup_model: r.backup_model, timeout_s: Number(r.timeout_s), max_tokens: Number(r.max_tokens), temperature: Number(r.temperature), daily_budget: Number(r.daily_budget), enabled: !!r.enabled } })
      toast(`路由 ${r.task} 已保存（v${res.route.version}）`, 'ok'); await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  const openPrompt = (p) => { setPromptDrawer(p); setPromptEdit({ ...p, changelog: '' }); setTestScenario('normal') }
  const savePrompt = async () => {
    if (!promptEdit) return
    setBusy('prompt-save')
    try {
      const res = await api('/ai/prompts/' + encodeURIComponent(promptEdit.id), { method: 'PUT', body: { system_prompt: promptEdit.system_prompt, user_template: promptEdit.user_template, changelog: promptEdit.changelog || promptEdit.changelog } })
      toast('草稿已保存，需重新测试通过后才能发布', 'ok'); setPromptEdit(res.prompt); setPromptDrawer(res.prompt); await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const testPrompt = async () => {
    if (!promptEdit) return
    setBusy('prompt-test')
    try {
      const res = await api(`/ai/prompts/${encodeURIComponent(promptEdit.id)}/test`, { method: 'POST', body: { scenario: testScenario } })
      setPromptEdit({ ...promptEdit, test_result: res.test_result })
      toast(res.passed ? `测试通过（${res.ai?.status} · ${res.ai?.label}）` : `测试未通过：${(res.test_result?.validation_errors || []).join('；') || res.ai?.status}`, res.passed ? 'ok' : 'error')
      await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const publishPrompt = async () => {
    if (!promptEdit) return
    setBusy('prompt-publish')
    try {
      const res = await api(`/ai/prompts/${encodeURIComponent(promptEdit.id)}/publish`, { method: 'POST' })
      toast(`已发布 ${res.prompt.id}${res.retired?.length ? `，旧版本归档：${res.retired.join('、')}` : ''}`, 'ok')
      setPromptEdit(res.prompt); setPromptDrawer(res.prompt); await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const rollbackPrompt = async (p) => {
    setBusy('prompt-rollback')
    try {
      const res = await api(`/ai/prompts/${encodeURIComponent(p.id)}/rollback`, { method: 'POST' })
      toast(`已回滚发布 ${res.prompt.id}`, 'ok'); await load(true)
      if (promptEdit?.id === p.id) { setPromptEdit(res.prompt); setPromptDrawer(res.prompt) }
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const createPrompt = async () => {
    setBusy('prompt-new')
    try {
      const res = await api('/ai/prompts', { method: 'POST', body: promptForm })
      toast(`草稿已创建：${res.prompt.id}`, 'ok'); setPromptNew(false); await load(true); openPrompt(res.prompt)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const runMock = async () => {
    setBusy('mock')
    try {
      const res = await api('/ai/mock/run', { method: 'POST', body: { task: mockTask, scenario: mockScenario } })
      setMockRes(res.result); await load(true)
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }

  const filteredTools = useMemo(() => {
    const ts = ov?.mcp_tools || []
    const kw = toolQ.trim().toLowerCase()
    return kw ? ts.filter((t) => (t.name || '').toLowerCase().includes(kw) || (t.description || '').toLowerCase().includes(kw)) : ts
  }, [ov, toolQ])

  if (!ov && !err) return <Loading height={300} text="加载 AI 接口配置…" />
  if (!ov && err) return <div className="page"><ErrorBox error={err} onRetry={load} /></div>

  const mcp = ov.mcp || {}
  const probe = ov.mcp_startup_probe || {}
  const usage = ov.usage || {}
  const tasks = ov.tasks || []
  const provList = ov.providers || []
  const prompts = (ov.prompts || []).filter((p) => !promptFilter || p.task === promptFilter)
  const selectedTask = tasks.find((t) => t.key === mockTask)

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">AI 接口配置与会话审计 <span className="badge badge-gold">OpenAI 兼容</span></div>
          <div className="page-sub">AI 仅负责资讯分类、因果链抽取、个股解释、复盘日报与进化假设，不参与确定性数值计算；无密钥或外部不可用时自动降级为 Mock / 规则模板，不阻塞核心行情、告警与排名。{ov.security_note}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={() => { load(); if (tab === 'calls') loadCalls(callsOffset) }}><RefreshCw size={12} />刷新</button></div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(6, minmax(0,1fr))' }}>
        <div className="stat clickable" onClick={() => setTab('mcp')}><div className="stat-label"><Server size={11} />Tushare MCP</div><div className={`stat-value ${mcp.connected ? 'okc' : 'dangerc'}`} style={{ fontSize: 17 }}>{mcp.connected ? '已连接' : (mcp.status === 'unavailable' ? '不可用' : mcp.status === 'untested' ? '未测试' : mcp.status)}</div><div className="stat-sub">工具 {mcp.tool_count ?? 0} 个 · 首选通道</div></div>
        <div className="stat clickable" onClick={() => setTab('mcp')}><div className="stat-label">MCP 最近调用</div><div className="stat-value" style={{ fontSize: 14, paddingTop: 5 }}>{fmt.time(mcp.last_call_at)}</div><div className="stat-sub">最近检测 {fmt.time(mcp.last_test_at)}</div></div>
        <div className="stat clickable" onClick={() => setTab('providers')}><div className="stat-label">AI 提供方</div><div className="stat-value">{provList.filter((p) => p.enabled).length} / {provList.length}</div><div className="stat-sub">启用 / 全部</div></div>
        <div className="stat clickable" onClick={() => setTab('prompts')}><div className="stat-label">已发布提示词</div><div className="stat-value">{prompts.filter((p) => p.status === 'published').length}</div><div className="stat-sub">草稿 {prompts.filter((p) => p.status === 'draft').length} 个</div></div>
        <div className="stat clickable" onClick={() => setTab('usage')}><div className="stat-label">今日用量 / 预算</div><div className="stat-value" style={{ fontSize: 17 }}>${fmt.num(usage.total_used, 2)} <span className="dim">/ ${fmt.num(ov.settings?.ai_daily_budget_usd, 0)}</span></div><div className="stat-sub">调用 {usage.calls_today ?? 0} 次 · 降级 {usage.degraded_today ?? 0} 次</div></div>
        <div className="stat clickable" onClick={() => setTab('calls')}><div className="stat-label">外网访问</div><div className="stat-value" style={{ fontSize: 16, paddingTop: 4 }}>{ov.settings?.allow_external_ai_in_demo ? '演示允许外网' : (ov.settings?.data_mode === 'demo' ? '演示仅 Mock' : '真实模式可外网')}</div><div className="stat-sub">AI 总开关 {ov.settings?.ai_enabled ? '开' : '关'}</div></div>
      </div>

      <Tabs tabs={[
        { key: 'mcp', label: 'MCP 连接', count: mcp.tool_count || 0 },
        { key: 'providers', label: '模型提供方', count: provList.length },
        { key: 'routes', label: '任务路由', count: routes.length },
        { key: 'prompts', label: '提示词管理', count: (ov.prompts || []).length },
        { key: 'calls', label: '调用审计' },
        { key: 'usage', label: '用量与降级测试' },
      ]} value={tab} onChange={setTab} />

      {/* ============ MCP ============ */}
      {tab === 'mcp' && (
        <div className="col" style={{ gap: 12 }}>
          <div className="grid g-2-1">
            <Panel title="Tushare 官方 MCP（首选数据通道）" subtitle={`${mcp.name || 'tushareMcp'} · ${mcp.transport || 'streamable_http'} · 协议 ${mcp.protocol_version || '—'}`}
              extra={<button className="btn btn-sm btn-primary" disabled={busy === 'mcp-test'} onClick={testMcp}>{busy === 'mcp-test' ? <><Spinner size={12} />检测中…</> : <><PlugZap size={12} />重新检测连通性</>}</button>}>
              <div className="col" style={{ gap: 10 }}>
                <div className={`callout ${mcp.connected ? 'ok' : (mcp.status === 'untested' ? 'warn' : 'danger')}`}>
                  <div className="row between">
                    <span className="row" style={{ gap: 6 }}>{mcp.connected ? <CheckCircle2 size={15} /> : <XCircle size={15} />}<b>{mcp.connected ? '已连接（可用）' : (mcp.status === 'unavailable' ? '不可用（已自动降级到演示数据，不影响启动）' : '尚未检测')}</b></span>
                    <span className="badge badge-muted">首选 preferred</span>
                  </div>
                  {!mcp.connected && mcp.last_error && <div className="small mt8">最近错误：{mcp.last_error}</div>}
                </div>
                <div className="grid g4" style={{ gap: 8 }}>
                  <div className="stat" style={{ padding: '8px 10px' }}><div className="stat-label">连接状态</div><div className={`stat-value ${mcp.connected ? 'okc' : 'dangerc'}`} style={{ fontSize: 17 }}>{mcp.connected ? '已连接' : '不可用'}</div><div className="stat-sub">{mcp.enabled ? '已启用' : '已停用'} · 环境变量 {mcp.env_enabled ? '开' : '关'}</div></div>
                  <div className="stat" style={{ padding: '8px 10px' }}><div className="stat-label">工具数量</div><div className="stat-value" style={{ fontSize: 17 }}>{mcp.tool_count ?? 0}</div><div className="stat-sub">initialize + tools/list 实测</div></div>
                  <div className="stat" style={{ padding: '8px 10px' }}><div className="stat-label">最近调用时间</div><div className="stat-value" style={{ fontSize: 14, paddingTop: 5 }}>{fmt.time(mcp.last_call_at)}</div><div className="stat-sub">最近检测 {fmt.time(mcp.last_test_at)}</div></div>
                  <div className="stat" style={{ padding: '8px 10px' }}><div className="stat-label">最近延迟</div><div className="stat-value" style={{ fontSize: 17 }}>{mcp.last_latency_ms ? `${fmt.int(mcp.last_latency_ms)} ms` : '—'}</div><div className="stat-sub">{mcp.server_info ? `${mcp.server_info.name} v${mcp.server_info.version}` : '—'}</div></div>
                </div>
                <div className="col" style={{ gap: 0 }}>
                  <KV label="服务地址"><span className="mono small">{mcp.base_url}</span></KV>
                  <KV label="令牌（脱敏）"><span className="mono">{mcp.token_masked || '未配置'}</span> <span className="dim small">仅从本地 .env 读取，不入库、不回显、不写日志</span></KV>
                  <KV label="可用工具统计">已加载 {mcp.tools_total ?? 0} 个；写操作/交易类工具不被系统调用，仅使用只读行情与基础数据工具</KV>
                </div>
              </div>
            </Panel>
            <Panel title="启动时真实探测结果" subtitle="服务启动时自动测试连通性、列出工具并真实调用一个行情工具">
              {probe.at ? (
                <div className="col" style={{ gap: 8 }}>
                  <div className="row wrap" style={{ gap: 6 }}>
                    <Badge tone={probe.connected ? 'green' : 'red'}>{probe.connected ? '启动探测成功' : '启动探测失败（已降级）'}</Badge>
                    <span className="badge badge-muted">工具 {probe.tool_count ?? 0}</span><span className="badge badge-muted">{fmt.time(probe.at)}</span>
                  </div>
                  {probe.probe && (
                    <>
                      <div className={`callout ${probe.probe.ok ? 'ok' : 'warn'} small`}>{probe.probe.message || (probe.probe.ok ? '真实调用成功' : '真实调用失败')}</div>
                      {probe.probe.ok && (
                        <div className="col" style={{ gap: 0 }}>
                          <KV label="工具"><span className="mono">{probe.probe.tool}</span></KV>
                          <KV label="参数"><span className="mono small">{JSON.stringify(probe.probe.arguments)}</span></KV>
                          <KV label="返回行数">{probe.probe.rows ?? 0} 行 · {probe.probe.latency_ms ?? '—'} ms</KV>
                          {probe.probe.sample && <KV label="样本"><span className="mono xsmall">{Object.entries(probe.probe.sample).slice(0, 9).map(([k, v]) => `${k}=${v}`).join('  ')}</span></KV>}
                        </div>
                      )}
                    </>
                  )}
                  <div className="note">真实模式的数据采集与交叉验证即使用 MCP 的 index_daily / daily / daily_basic / limit_list_d / limit_step / top_list / top_inst / dc_index / dc_member 等工具；详情见下方能力覆盖与工具调用测试。</div>
                </div>
              ) : <div className="note">尚无启动探测记录，点击左侧「重新检测连通性」。</div>}
            </Panel>
          </div>

          <Panel title="MCP 能力覆盖（可覆盖的数据类型）" subtitle="来自真实 MCP 工具探测；covered 表示已验证可真实调用，missing 标注待配置/权限不足">
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>数据类型</th><th>覆盖</th><th>使用的 MCP 工具</th><th>关键字段</th><th>系统用途</th><th>缺口 / 待配置</th></tr></thead>
              <tbody>
                {Object.entries(ov.mcp_coverage || {}).map(([k, v]) => (
                  <tr key={k}>
                    <td className="bold">{k}</td>
                    <td>{v.covered ? <Badge tone="green">已覆盖</Badge> : <Badge tone="amber">待配置</Badge>}</td>
                    <td className="mono xsmall">{(v.tools || []).join(', ')}</td>
                    <td className="xsmall muted">{(v.fields || []).slice(0, 8).join(', ')}</td>
                    <td className="small">{v.used_for}</td>
                    <td className="small warnc">{(v.missing || []).join('；') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          </Panel>

          <div className="grid g-2-3">
            <Panel title="白名单工具调用测试" subtitle="仅允许只读行情类工具；调用记录写入 MCP 调用审计">
              <div className="col" style={{ gap: 8 }}>
                <Field label="工具（白名单）"><select value={callTool} onChange={(e) => pickTool(e.target.value)}>{(ov.mcp_whitelist || []).map((t) => <option key={t} value={t}>{t}</option>)}</select></Field>
                <Field label="arguments（JSON）"><textarea value={callArgs} onChange={(e) => setCallArgs(e.target.value)} rows={5} /></Field>
                <button className="btn btn-primary" disabled={busy === 'mcp-call'} onClick={runTool}>{busy === 'mcp-call' ? <><Spinner />真实调用中…</> : <><Play size={13} />调用 {callTool}</>}</button>
                {callRes && (
                  callRes.ok ? (
                    <div className="col" style={{ gap: 6 }}>
                      <div className="callout ok small">调用成功：<b>{callRes.tool}</b> 返回 {callRes.total} 行（预览前 {callRes.preview?.length || 0} 行 · {callRes.latency_ms} ms{callRes.truncated ? ' · 已截断' : ''}）</div>
                      {callRes.preview?.length > 0 && (
                        <div className="tbl-wrap" style={{ maxHeight: 220 }}><table className="tbl compact">
                          <thead><tr>{callRes.columns.slice(0, 9).map((c) => <th key={c}>{c}</th>)}</tr></thead>
                          <tbody>{callRes.preview.slice(0, 10).map((r, i) => <tr key={i}>{callRes.columns.slice(0, 9).map((c) => <td key={c} className="mono xsmall">{typeof r[c] === 'object' ? JSON.stringify(r[c]) : String(r[c] ?? '')}</td>)}</tr>)}</tbody>
                        </table></div>
                      )}
                    </div>
                  ) : <div className="callout danger small">调用失败：{callRes.error}{callRes.message ? `（${callRes.message}）` : ''}</div>
                )}
                <div className="note">工具失败（如权限不足 40203）不会影响系统其他功能；真实模式下拉取失败会自动标注待配置并保留已有数据。</div>
              </div>
            </Panel>

            <Panel title={`MCP 工具清单（${filteredTools.length} / ${mcp.tools_total ?? 0}）`} subtitle="启动时从 tools/list 实测获取并持久化；可按名称/描述筛选"
              extra={<input className="search-inline" placeholder="筛选工具，如 limit / daily / top_" value={toolQ} onChange={(e) => setToolQ(e.target.value)} />}>
              <div className="tbl-wrap" style={{ maxHeight: 330 }}>
                <table className="tbl compact">
                  <thead><tr><th>工具名</th><th>描述</th><th>参数</th><th></th></tr></thead>
                  <tbody>
                    {filteredTools.slice(0, 80).map((t) => (
                      <tr key={t.name}>
                        <td className="mono gold small">{t.name}</td>
                        <td className="small muted" style={{ maxWidth: 360 }}>{String(t.description || '').slice(0, 110)}</td>
                        <td className="xsmall muted">{(t.properties || []).slice(0, 4).join(', ')}</td>
                        <td>{(ov.mcp_whitelist || []).includes(t.name) && <button className="btn btn-xs btn-blue" onClick={() => pickTool(t.name)}>测试</button>}</td>
                      </tr>
                    ))}
                    {filteredTools.length === 0 && <tr><td colSpan={4} className="tbl-empty">没有匹配的工具{!mcp.connected ? '（MCP 未连接）' : ''}</td></tr>}
                  </tbody>
                </table>
              </div>
              {filteredTools.length > 80 && <div className="note mt8">仅显示前 80 个匹配工具；使用搜索框缩小范围。</div>}
            </Panel>
          </div>

          <Panel pad={false} title="MCP 调用记录（最近 15 条）" subtitle="每次真实同步或手动测试调用均写入审计（不含令牌）">
            <div className="tbl-wrap"><table className="tbl compact">
              <thead><tr><th>时间</th><th>工具</th><th>用途</th><th>参数</th><th>状态</th><th className="r">行数</th><th className="r">耗时</th><th>错误</th></tr></thead>
              <tbody>
                {(ov.mcp_recent_calls || []).map((c) => (
                  <tr key={c.id}><td className="mono xsmall">{fmt.time(c.created_at)}</td><td className="mono gold small">{c.tool}</td><td className="small">{c.purpose}</td><td className="mono xsmall muted">{JSON.stringify(c.arguments_preview).slice(0, 90)}</td><td><span className={`vbadge ${c.status === 'ok' ? 'v-ok' : 'v-conflict'}`}>{c.status === 'ok' ? '成功' : '失败'}</span></td><td className="r num">{c.rows}</td><td className="r num">{c.latency_ms} ms</td><td className="small dangerc" style={{ color: '#ff9aa3' }}>{c.error || '—'}</td></tr>
                ))}
                {(ov.mcp_recent_calls || []).length === 0 && <tr><td colSpan={8} className="tbl-empty">暂无 MCP 调用记录</td></tr>}
              </tbody>
            </table></div>
          </Panel>
        </div>
      )}

      {/* ============ Providers ============ */}
      {tab === 'providers' && (
        <Panel pad={false} title={`模型提供方（${provList.length}）`} subtitle="OpenAI 兼容接口：base_url / api_key / model 均可配置；API Key 仅写入时提交，加密存储，写后只显示末四位"
          extra={<button className="btn btn-sm btn-primary" onClick={() => openProv(null)}><Plus size={12} />新增提供方</button>}>
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>ID / 名称</th><th>类型 / 地址</th><th>默认模型</th><th>密钥（脱敏）</th><th className="r">优先级</th><th className="r">预算（日）</th><th>状态 / 健康</th><th>最近测试</th><th className="r">操作</th></tr></thead>
            <tbody>
              {provList.map((p) => (
                <tr key={p.id}>
                  <td><div className="name-cell"><span className="bold">{p.name}</span><small>{p.id}</small></div></td>
                  <td><div className="small">{p.provider_type}</div><div className="xsmall mono dim" style={{ maxWidth: 240, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={p.base_url}>{p.base_url}</div></td>
                  <td><div className="mono small">{p.default_model}</div><div className="xsmall dim">{(p.models || []).slice(0, 3).join(', ')}</div></td>
                  <td><span className="mono small">{p.key_mask || '未配置'}</span><div className="xsmall dim">来源 { { mock: 'Mock（无需密钥）', db: '数据库（加密）', env: '环境变量', none: '未配置' }[p.key_source] || p.key_source }</div></td>
                  <td className="r num">{p.priority}</td>
                  <td className="r num">${fmt.num(p.daily_budget, 2)}</td>
                  <td><Badge tone={p.enabled ? 'green' : 'muted'}>{p.enabled ? '启用' : '停用'}</Badge> <Badge tone={p.health === 'healthy' ? 'green' : p.health === 'unconfigured' ? 'muted' : p.health === 'unhealthy' ? 'red' : 'amber'}>{ { healthy: '健康', untested: '待测试', unconfigured: '未配置密钥', unhealthy: '不可用', degraded: '降级' }[p.health] || p.health }</Badge></td>
                  <td className="small">{fmt.time(p.last_test_at) || '—'}{p.last_error && <div className="xsmall dangerc" title={p.last_error}>{String(p.last_error).slice(0, 36)}</div>}</td>
                  <td className="r"><div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                    <button className="btn btn-xs btn-blue" disabled={busy === 'prov-test:' + p.id} onClick={() => testProv(p)}>{busy === 'prov-test:' + p.id ? <Spinner size={10} /> : <TestTube2 size={10} />}测试</button>
                    <button className="btn btn-xs" onClick={() => openProv(p)}><Edit3 size={10} />编辑</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table></div>
          <div className="panel-body note">演示模式下即使配置了真实提供方，默认也不会访问外网（防止意外消耗）；如需在演示模式真实调用，请到「系统设置 → 基本设置」开启「演示模式允许访问外部 AI」并确保服务环境变量允许。真实提供方测试会发起一次最小 chat/completions 请求；失败不影响其他路由（可配置备用路由或降级规则模板）。</div>
        </Panel>
      )}

      {/* ============ Routes ============ */}
      {tab === 'routes' && (
        <Panel pad={false} title="按任务路由（OpenAI 兼容）" subtitle="每个任务可独立配置主/备提供方、模型、超时、最大输出、温度、日预算与启用状态；保存即版本 +1 并写入审计">
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th style={{ width: 220 }}>任务</th><th>主提供方 / 模型</th><th>备用提供方 / 模型</th><th>超时 / Tokens / 温度</th><th>日预算($)</th><th>启用</th><th>版本</th><th className="r">操作</th></tr></thead>
            <tbody>
              {routes.map((r) => {
                const cur = routes.find((x) => x.task === r.task) || r
                return (
                  <tr key={r.task}>
                    <td><div className="name-cell"><span className="bold">{TASK_LABEL[r.task] || r.name}</span><small>{r.task}</small></div><div className="xsmall dim" style={{ marginTop: 2 }}>降级：{r.fallback}</div></td>
                    <td>
                      <select value={cur.primary_provider_id || ''} onChange={(e) => { const pid = e.target.value; const p = provList.find((x) => x.id === pid); setRouteField(r.task, 'primary_provider_id', pid); setRouteField(r.task, 'primary_model', p?.default_model || '') }} style={{ marginBottom: 4 }}>
                        <option value="">（未指定，走降级）</option>{provList.map((p) => <option key={p.id} value={p.id}>{p.name}（{p.id}）</option>)}
                      </select>
                      <select value={cur.primary_model || ''} onChange={(e) => setRouteField(r.task, 'primary_model', e.target.value)}>
                        {[...new Set([cur.primary_model, ...((provList.find((p) => p.id === cur.primary_provider_id)?.models) || [])].filter(Boolean))].map((m) => <option key={m} value={m}>{m}</option>)}
                        {!cur.primary_model && <option value="">默认模型</option>}
                      </select>
                    </td>
                    <td>
                      <select value={cur.backup_provider_id || ''} onChange={(e) => { const pid = e.target.value; const p = provList.find((x) => x.id === pid); setRouteField(r.task, 'backup_provider_id', pid); setRouteField(r.task, 'backup_model', p?.default_model || '') }} style={{ marginBottom: 4 }}>
                        <option value="">无备用</option>{provList.filter((p) => p.id !== cur.primary_provider_id).map((p) => <option key={p.id} value={p.id}>{p.name}（{p.id}）</option>)}
                      </select>
                      <input value={cur.backup_model || ''} onChange={(e) => setRouteField(r.task, 'backup_model', e.target.value)} placeholder="备用模型" />
                    </td>
                    <td><div className="row" style={{ gap: 4 }}>
                      <input type="number" value={cur.timeout_s} onChange={(e) => setRouteField(r.task, 'timeout_s', e.target.value)} style={{ width: 58 }} title="超时秒" />
                      <input type="number" value={cur.max_tokens} onChange={(e) => setRouteField(r.task, 'max_tokens', e.target.value)} style={{ width: 72 }} title="最大输出 tokens" />
                      <input type="number" step="0.1" value={cur.temperature} onChange={(e) => setRouteField(r.task, 'temperature', e.target.value)} style={{ width: 58 }} title="温度" />
                    </div></td>
                    <td><input type="number" step="0.5" value={cur.daily_budget} onChange={(e) => setRouteField(r.task, 'daily_budget', e.target.value)} style={{ width: 76 }} /></td>
                    <td><Toggle checked={!!cur.enabled} onChange={(v) => setRouteField(r.task, 'enabled', v)} /></td>
                    <td className="num">v{cur.version}</td>
                    <td className="r"><div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                      <button className="btn btn-xs btn-blue" disabled={busy === 'route:' + r.task} onClick={() => saveRoute(cur)}>{busy === 'route:' + r.task ? <Spinner size={10} /> : <Save size={10} />}保存</button>
                      <button className="btn btn-xs" onClick={() => { setTab('usage'); setMockTask(r.task) }}><FlaskConical size={10} />试跑</button>
                    </div></td>
                  </tr>
                )
              })}
            </tbody>
          </table></div>
          <div className="panel-body note">路由选择逻辑：任务启用且未超日预算 → 主提供方（若可用密钥/健康）→ 失败或超时自动尝试备用提供方 → 仍失败或输出未通过结构化校验 → 规则模板降级并标记 degraded；所有尝试写入调用审计。</div>
        </Panel>
      )}

      {/* ============ Prompts ============ */}
      {tab === 'prompts' && (
        <div className="col" style={{ gap: 12 }}>
          <Panel pad={false} title={`提示词版本管理（${prompts.length}）`} subtitle="修改只能通过草稿 → 测试通过 → 发布；旧发布版本自动归档（retired），可回滚到任何测试通过的历史版本"
            extra={<div className="row" style={{ gap: 6 }}>
              <select value={promptFilter} onChange={(e) => setPromptFilter(e.target.value)} style={{ width: 190 }}>{tasks.map((t) => <option key={t.key} value={t.key}>{TASK_LABEL[t.key] || t.name}</option>)}</select>
              <button className="btn btn-sm btn-primary" onClick={() => { setPromptForm({ task: promptFilter || 'ai.causal_extract', system_prompt: '', user_template: '', changelog: '' }); setPromptNew(true) }}><Plus size={12} />新建草稿</button>
            </div>}>
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>任务</th><th>提示词 ID / 版本</th><th>状态</th><th>测试结果</th><th>变更说明</th><th>更新</th><th className="r">操作</th></tr></thead>
              <tbody>
                {prompts.map((p) => {
                  const [stLabel, stCls] = PROMPT_STATUS[p.status] || [p.status, 'v-stale']
                  const tr = p.test_result || {}
                  return (
                    <tr key={p.id} className="clickable" onClick={() => openPrompt(p)}>
                      <td className="small">{TASK_LABEL[p.task] || p.task}</td>
                      <td><div className="name-cell"><span className="mono gold">{p.prompt_id}</span><small>{p.version} · {p.id}</small></div></td>
                      <td><span className={`vbadge ${stCls}`}>{stLabel}</span></td>
                      <td className="small">{tr.tested_at ? <><span className={tr.passed ? 'okc' : 'dangerc'}>{tr.passed ? '通过' : '未通过'}</span> <span className="dim">· {tr.scenario} · {tr.status} · {fmt.time(tr.tested_at)}</span></> : <span className="dim">未测试</span>}</td>
                      <td className="small muted" style={{ maxWidth: 220 }}>{p.changelog}</td>
                      <td className="small">{p.updated_by}<div className="xsmall dim">{fmt.time(p.updated_at)}</div></td>
                      <td className="r" onClick={(ev) => ev.stopPropagation()}><div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                        <button className="btn btn-xs" onClick={() => openPrompt(p)}><FileText size={10} />查看/测试</button>
                        {p.status === 'retired' && (p.test_result?.passed) && <button className="btn btn-xs btn-blue" disabled={busy === 'prompt-rollback'} onClick={() => rollbackPrompt(p)}><RotateCcw size={10} />回滚发布</button>}
                      </div></td>
                    </tr>
                  )
                })}
                {prompts.length === 0 && <tr><td colSpan={7} className="tbl-empty">该任务暂无提示词</td></tr>}
              </tbody>
            </table></div>
          </Panel>
        </div>
      )}

      {/* ============ Calls ============ */}
      {tab === 'calls' && (
        <Panel pad={false} title="AI 调用审计" subtitle="每次调用（含失败、重试、降级、Mock、缓存命中）均记录；输入输出仅保留预览，避免存储大段原文与敏感信息">
          <div className="panel-body row wrap" style={{ gap: 8 }}>
            <select value={cf.task} onChange={(e) => { setCf({ ...cf, task: e.target.value }); setCallsOffset(0) }} style={{ width: 190 }}><option value="">全部任务</option>{tasks.map((t) => <option key={t.key} value={t.key}>{TASK_LABEL[t.key] || t.name}</option>)}</select>
            <select value={cf.status} onChange={(e) => { setCf({ ...cf, status: e.target.value }); setCallsOffset(0) }} style={{ width: 130 }}><option value="">全部状态</option>{Object.entries(CALL_STATUS).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}</select>
            <select value={cf.degraded} onChange={(e) => { setCf({ ...cf, degraded: e.target.value }); setCallsOffset(0) }} style={{ width: 130 }}><option value="">降级：全部</option><option value="true">已降级</option><option value="false">未降级</option></select>
            <input className="search-inline" placeholder="对象 / 模型 / 提供方 / call_id" value={cf.q} onChange={(e) => { setCf({ ...cf, q: e.target.value }); setCallsOffset(0) }} />
            <button className="btn btn-sm" onClick={() => loadCalls(callsOffset)}><RefreshCw size={12} />刷新</button>
          </div>
          {!calls ? <Loading /> : (
            <>
              <div className="tbl-wrap" style={{ maxHeight: 520 }}><table className="tbl">
                <thead><tr><th>时间</th><th>调用 ID</th><th>任务 / 对象</th><th>提供方 / 模型</th><th>状态</th><th>降级</th><th className="r">耗时</th><th className="r">Tokens / 费用</th><th>提示词</th><th>操作人</th></tr></thead>
                <tbody>
                  {(calls.items || []).map((c) => {
                    const [stLabel, stCls] = CALL_STATUS[c.status] || [c.status, 'v-single']
                    return (
                      <tr key={c.id} className="clickable" onClick={() => setCallDetail(c)}>
                        <td className="mono xsmall">{fmt.time(c.created_at)}</td>
                        <td className="mono xsmall">{c.id}</td>
                        <td><div className="name-cell"><span>{TASK_LABEL[c.task] || c.task}</span><small>{c.related_object || '—'}</small></div></td>
                        <td className="small">{c.provider_name || c.provider_id || '—'}<div className="xsmall mono dim">{c.model || '—'}</div></td>
                        <td><span className={`vbadge ${stCls}`}>{stLabel}</span>{c.http_status && <span className="xsmall dim"> HTTP {c.http_status}</span>}</td>
                        <td>{c.degraded ? <Badge tone="amber">降级{c.fallback_from ? ` · 自 ${c.fallback_from}` : ''}</Badge> : <span className="dim">—</span>}{c.cache_hit && <Badge tone="blue">缓存</Badge>}</td>
                        <td className="r num">{c.latency_ms} ms</td>
                        <td className="r num xsmall">{(c.prompt_tokens || 0) + (c.completion_tokens || 0)} / ${fmt.num(c.cost || 0, 4)}</td>
                        <td className="small">{c.prompt_version || '—'}</td>
                        <td className="small">{c.operator || '—'}</td>
                      </tr>
                    )
                  })}
                  {(calls.items || []).length === 0 && <tr><td colSpan={10} className="tbl-empty">没有符合条件的调用记录</td></tr>}
                </tbody>
              </table></div>
              <div className="panel-body row between">
                <span className="note">第 {calls.total === 0 ? 0 : calls.offset + 1}–{Math.min(calls.offset + calls.limit, calls.total)} 条，共 {calls.total} 条</span>
                <div className="row" style={{ gap: 6 }}>
                  <button className="btn btn-sm" disabled={callsOffset <= 0} onClick={() => setCallsOffset(Math.max(0, callsOffset - 25))}>上一页</button>
                  <button className="btn btn-sm" disabled={callsOffset + 25 >= calls.total} onClick={() => setCallsOffset(callsOffset + 25)}>下一页</button>
                </div>
              </div>
            </>
          )}
        </Panel>
      )}

      {/* ============ Usage & mock ============ */}
      {tab === 'usage' && (
        <div className="col" style={{ gap: 12 }}>
          <div className="grid g-2-1">
            <Panel title={`今日用量（${usage.date || '—'}）`} subtitle={`已用 $${fmt.num(usage.total_used, 4)} / 全局日预算 $${fmt.num(usage.global_budget, 2)} · 调用 ${usage.calls_today ?? 0} 次（成功 ${usage.success_today ?? 0} / 降级 ${usage.degraded_today ?? 0}）`}>
              <div className="progress mb8"><div style={{ width: `${Math.min(100, usage.global_budget ? (usage.total_used / usage.global_budget) * 100 : 0)}%` }} /></div>
              <div className="grid g2" style={{ gap: 12 }}>
                <div>
                  <div className="bold mb8">按任务</div>
                  <table className="tbl compact"><thead><tr><th>任务</th><th className="r">费用</th><th className="r">预算</th><th className="r">调用</th></tr></thead>
                    <tbody>{(usage.routes || []).map((u) => <tr key={u.task}><td className="small">{TASK_LABEL[u.task] || u.task}</td><td className="r num">${fmt.num(u.used, 4)}</td><td className="r num muted">${fmt.num(u.limit, 2)}</td><td className="r num">{u.calls}</td></tr>)}</tbody>
                  </table>
                </div>
                <div>
                  <div className="bold mb8">按提供方</div>
                  <table className="tbl compact"><thead><tr><th>提供方</th><th className="r">费用</th><th className="r">预算</th><th className="r">调用</th></tr></thead>
                    <tbody>{(usage.providers || []).map((u) => <tr key={u.id}><td className="small">{u.name}</td><td className="r num">${fmt.num(u.used, 4)}</td><td className="r num muted">${fmt.num(u.limit, 2)}</td><td className="r num">{u.calls}</td></tr>)}</tbody>
                  </table>
                </div>
              </div>
              <div className="note mt8">预算护栏：超过提供方/任务/全局日预算后不再发起真实外网调用，直接降级为规则模板并记录 budget_exceeded；演示 Mock 不产生费用。全局预算与演示外网开关在「系统设置 → 基本设置」调整。</div>
            </Panel>
            <Panel title="结构化输出与降级验证" subtitle="使用 Mock 提供方测试各场景，不消耗真实额度">
              <div className="col" style={{ gap: 8 }}>
                <Field label="任务"><select value={mockTask} onChange={(e) => { setMockTask(e.target.value); setMockRes(null) }}>{tasks.map((t) => <option key={t.key} value={t.key}>{TASK_LABEL[t.key] || t.name}</option>)}</select></Field>
                <Field label="场景"><select value={mockScenario} onChange={(e) => { setMockScenario(e.target.value); setMockRes(null) }}>{(ov.scenarios || []).map((s) => <option key={s.key} value={s.key}>{s.label} · {s.key}</option>)}</select></Field>
                <div className="note">{(ov.scenarios || []).find((s) => s.key === mockScenario)?.description || ''} {selectedTask ? `输出必填字段：${(selectedTask.required || []).join(', ')}` : ''}</div>
                <button className="btn btn-primary" disabled={busy === 'mock'} onClick={runMock}>{busy === 'mock' ? <><Spinner />运行中…</> : <><FlaskConical size={13} />运行场景测试</>}</button>
                {mockRes && (
                  <div className="col" style={{ gap: 6 }}>
                    <div className={`callout ${mockRes.degraded ? 'warn' : 'ok'} small`}>
                      <div className="row wrap" style={{ gap: 6 }}>
                        <Badge tone={mockRes.status === 'ok' || mockRes.status === 'ok_mock' ? 'green' : 'amber'}>{mockRes.status}</Badge>
                        <span className="badge badge-muted">{mockRes.label}</span>
                        <span className="badge badge-muted">尝试 {mockRes.attempts} 次</span>
                        <span className="badge badge-muted">{mockRes.provider} / {mockRes.model}</span>
                      </div>
                      {mockRes.degrade_reason && <div className="mt8">降级原因：{mockRes.degrade_reason}</div>}
                      {(mockRes.validation_errors || []).length > 0 && <div className="mt8">校验错误：{mockRes.validation_errors.join('；')}</div>}
                      {mockRes.error_code && <div className="mt8">错误码：{mockRes.error_code}</div>}
                    </div>
                    <div className="code" style={{ maxHeight: 240 }}>{jsonPreview(mockRes.data)}</div>
                    <div className="note">调用 ID {mockRes.call_id} · 提示词 {mockRes.prompt_version} · 可在「调用审计」查看完整记录（含 attempts=2 的修复重试）。</div>
                  </div>
                )}
              </div>
            </Panel>
          </div>
          <Panel pad={false} title="最近调用（15 条）">
            <div className="tbl-wrap"><table className="tbl compact">
              <thead><tr><th>时间</th><th>调用 ID</th><th>任务</th><th>提供方 / 模型</th><th>状态</th><th>降级</th><th className="r">尝试</th><th>校验错误</th><th className="r">耗时</th></tr></thead>
              <tbody>{(ov.recent_calls || []).map((c) => <tr key={c.id} className="clickable" onClick={() => { setTab('calls'); setCallsOffset(0); setCallDetail(c) }}><td className="mono xsmall">{fmt.time(c.created_at)}</td><td className="mono xsmall">{c.id}</td><td className="small">{c.task}</td><td className="small">{c.provider_name} / {c.model}</td><td className="small">{c.status}</td><td>{c.degraded ? <Badge tone="amber">是</Badge> : '—'}</td><td className="r num">{c.attempt}</td><td className="small dangerc" style={{ color: '#ff9aa3' }}>{(c.validation_errors || []).join('；') || '—'}</td><td className="r num">{c.latency_ms} ms</td></tr>)}</tbody>
            </table></div>
          </Panel>
        </div>
      )}

      {/* 提供方编辑 */}
      <Modal open={!!provEdit} onClose={() => !busy && setProvEdit(null)} title={provEdit ? (provEdit.isNew ? '新增模型提供方（OpenAI 兼容）' : `编辑提供方 · ${provEdit.id}`) : ''} width={640}
        footer={<><button className="btn" disabled={busy === 'prov-save'} onClick={() => setProvEdit(null)}>取消</button><button className="btn btn-primary" disabled={busy === 'prov-save'} onClick={saveProv}>{busy === 'prov-save' ? <Spinner /> : <><Save size={13} />保存</>}</button></>}>
        {provEdit && (
          <div className="col" style={{ gap: 10 }}>
            {provEdit.key_source === 'mock' && <div className="callout info">演示 Mock 提供方零凭证可用，不可修改地址与密钥；可以调整名称、启停与优先级。</div>}
            <div className="form-grid">
              {provEdit.isNew && <Field label="ID（字母/数字/下划线/短横线）"><input value={provEdit.id} onChange={(e) => setProvEdit({ ...provEdit, id: e.target.value })} placeholder="例如 deepseek_prod" /></Field>}
              <Field label="名称"><input value={provEdit.name} onChange={(e) => setProvEdit({ ...provEdit, name: e.target.value })} /></Field>
              {provEdit.isNew && <Field label="类型"><select value={provEdit.provider_type} onChange={(e) => setProvEdit({ ...provEdit, provider_type: e.target.value })}><option value="openai_compatible">OpenAI 兼容</option><option value="mock">Mock（仅演示）</option></select></Field>}
              <div className="full"><Field label="Base URL" hint="不含密钥参数；真实调用走 {base_url}/chat/completions"><input value={provEdit.base_url} disabled={provEdit.key_source === 'mock'} onChange={(e) => setProvEdit({ ...provEdit, base_url: e.target.value })} placeholder="https://api.openai.com/v1" /></Field></div>
              <Field label="默认模型"><input value={provEdit.default_model} disabled={provEdit.key_source === 'mock'} onChange={(e) => setProvEdit({ ...provEdit, default_model: e.target.value })} /></Field>
              <Field label="可选模型（逗号分隔）"><input value={provEdit.modelsText} onChange={(e) => setProvEdit({ ...provEdit, modelsText: e.target.value })} placeholder="gpt-4o-mini, gpt-4o" /></Field>
              <div className="full">
                <Field label={`API Key ${provEdit.isNew ? '（写入后加密存储，不再回显）' : '（留空表示不修改；当前：' + provEdit.key_mask + '）'}`}>
                  <input type="password" autoComplete="new-password" value={provEdit.api_key} disabled={provEdit.key_source === 'mock'} onChange={(e) => setProvEdit({ ...provEdit, api_key: e.target.value })} placeholder={provEdit.isNew ? 'sk-…' : '不修改请留空'} />
                </Field>
                {!provEdit.isNew && provEdit.key_source === 'db' && <label className="row small muted mt8" style={{ cursor: 'pointer' }}><input type="checkbox" checked={!!provEdit.clear_key} onChange={(e) => setProvEdit({ ...provEdit, clear_key: e.target.checked })} style={{ width: 'auto' }} />清除已保存的 API Key</label>}
              </div>
              <Field label="超时（秒）"><input type="number" value={provEdit.timeout_s} onChange={(e) => setProvEdit({ ...provEdit, timeout_s: e.target.value })} /></Field>
              <Field label="最大输出 tokens"><input type="number" value={provEdit.max_tokens} onChange={(e) => setProvEdit({ ...provEdit, max_tokens: e.target.value })} /></Field>
              <Field label="温度"><input type="number" step="0.1" value={provEdit.temperature} onChange={(e) => setProvEdit({ ...provEdit, temperature: e.target.value })} /></Field>
              <Field label="日预算（USD）"><input type="number" step="0.5" value={provEdit.daily_budget} onChange={(e) => setProvEdit({ ...provEdit, daily_budget: e.target.value })} /></Field>
              <Field label="优先级（1 最高）"><input type="number" value={provEdit.priority} onChange={(e) => setProvEdit({ ...provEdit, priority: e.target.value })} /></Field>
              <Field label="启用"><Toggle checked={!!provEdit.enabled} onChange={(v) => setProvEdit({ ...provEdit, enabled: v })} label={provEdit.enabled ? '已启用' : '已停用'} /></Field>
            </div>
            <div className="note">保存提供方不会自动切换现有任务路由；请到「任务路由」页签选择该提供方。API Key 保存后只显示掩码与末四位；本弹窗关闭即清空输入。</div>
          </div>
        )}
      </Modal>

      {/* 提示词详情抽屉 */}
      <Drawer open={!!promptDrawer} onClose={() => { setPromptDrawer(null); setPromptEdit(null) }} width={720}
        title={promptDrawer ? `${promptDrawer.prompt_id} · ${promptDrawer.version}` : ''}
        subtitle={promptDrawer ? `${TASK_LABEL[promptDrawer.task] || promptDrawer.task} · ${PROMPT_STATUS[promptDrawer.status]?.[0] || promptDrawer.status} · 更新 ${fmt.time(promptDrawer.updated_at)} by ${promptDrawer.updated_by}` : ''}
        footer={promptEdit ? (
          <>
            {promptEdit.status !== 'published' && <button className="btn" disabled={busy === 'prompt-save'} onClick={savePrompt}><Save size={13} />保存草稿</button>}
            {promptEdit.status !== 'published' && <button className="btn btn-blue" disabled={busy === 'prompt-test'} onClick={testPrompt}>{busy === 'prompt-test' ? <Spinner size={12} /> : <TestTube2 size={12} />}用场景测试</button>}
            {promptEdit.status !== 'published' && <button className="btn btn-primary" disabled={busy === 'prompt-publish' || !promptEdit.test_result?.passed || (promptEdit.test_result?.tested_at || '') < (promptEdit.updated_at || '')} onClick={publishPrompt} title={!promptEdit.test_result?.passed ? '必须先测试通过' : ''}>{busy === 'prompt-publish' ? <Spinner size={12} /> : <Rocket size={12} />}发布该版本</button>}
            {promptEdit.status === 'retired' && promptEdit.test_result?.passed && <button className="btn btn-blue" disabled={busy === 'prompt-rollback'} onClick={() => rollbackPrompt(promptEdit)}><RotateCcw size={13} />回滚发布此版本</button>}
          </>
        ) : null}>
        {promptEdit && (
          <div className="col" style={{ gap: 10 }}>
            <div className="row wrap" style={{ gap: 6 }}>
              <span className={`vbadge ${(PROMPT_STATUS[promptEdit.status] || [0, 'v-stale'])[1]}`}>{(PROMPT_STATUS[promptEdit.status] || [promptEdit.status])[0]}</span>
              <span className="badge badge-muted">创建 {promptEdit.created_by} · {fmt.time(promptEdit.created_at)}</span>
              <span className="badge badge-gold">必填输出：{(promptEdit.required || []).join(', ')}</span>
            </div>
            {promptEdit.status === 'published' && <div className="callout ok small">当前发布版本：线上任务使用该提示词。已发布内容只读，如需修改请新建草稿版本并测试发布。AI 仍会做结构化校验；提示词中禁止要求模型编造数据或给出买卖指令。</div>}
            {promptEdit.status !== 'published' && <div className="callout info small">编辑后需重新点击「用场景测试」，测试通过（结构化校验无错误）后才可发布；发布后旧发布版本自动归档为 retired。</div>}
            <Field label="System Prompt"><textarea rows={7} value={promptEdit.system_prompt} disabled={promptEdit.status === 'published'} onChange={(e) => setPromptEdit({ ...promptEdit, system_prompt: e.target.value })} /></Field>
            <Field label="User Template" hint="使用 {{变量}} 插值"><textarea rows={8} value={promptEdit.user_template} disabled={promptEdit.status === 'published'} onChange={(e) => setPromptEdit({ ...promptEdit, user_template: e.target.value })} /></Field>
            {promptEdit.status !== 'published' && <Field label="变更说明"><input value={promptEdit.changelog || ''} onChange={(e) => setPromptEdit({ ...promptEdit, changelog: e.target.value })} placeholder="例如：收紧证据引用要求，明确缺失证据输出" /></Field>}
            <div className="row wrap" style={{ gap: 8, alignItems: 'flex-end' }}>
              <div style={{ width: 200 }}><Field label="测试场景"><select value={testScenario} onChange={(e) => setTestScenario(e.target.value)}>{(ov.scenarios || []).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select></Field></div>
              <span className="note">测试使用任务样例数据与 Mock 提供方（不消耗真实额度）；测试结果保存到 test_result。</span>
            </div>
            {promptEdit.test_result?.tested_at && (
              <div className={`callout ${promptEdit.test_result.passed ? 'ok' : 'danger'}`}>
                <div className="row wrap" style={{ gap: 6 }}>
                  <Badge tone={promptEdit.test_result.passed ? 'green' : 'red'}>{promptEdit.test_result.passed ? '测试通过' : '测试未通过'}</Badge>
                  <span className="badge badge-muted">场景 {promptEdit.test_result.scenario}</span><span className="badge badge-muted">状态 {promptEdit.test_result.status}</span>
                  <span className="badge badge-muted">尝试 {promptEdit.test_result.attempts}</span><span className="badge badge-muted">{fmt.time(promptEdit.test_result.tested_at)}</span>
                </div>
                {promptEdit.test_result.degrade_reason && <div className="small mt8">降级：{promptEdit.test_result.degrade_reason}</div>}
                {(promptEdit.test_result.validation_errors || []).length > 0 && <div className="small mt8">校验错误：{promptEdit.test_result.validation_errors.join('；')}</div>}
                {promptEdit.test_result.output && <div className="code mt8" style={{ maxHeight: 220 }}>{jsonPreview(promptEdit.test_result.output)}</div>}
              </div>
            )}
            <div className="note">变量：{(promptEdit.variables || []).join('、')}。所有 AI 输出都会经过必填字段、类型、枚举、证据引用校验；失败时自动尝试修复重试，再失败则降级为规则模板并标记 degraded。</div>
          </div>
        )}
      </Drawer>

      {/* 新建提示词草稿 */}
      <Modal open={promptNew} onClose={() => !busy && setPromptNew(false)} title="新建提示词草稿" width={680}
        footer={<><button className="btn" disabled={busy === 'prompt-new'} onClick={() => setPromptNew(false)}>取消</button><button className="btn btn-primary" disabled={busy === 'prompt-new'} onClick={createPrompt}>{busy === 'prompt-new' ? <Spinner /> : '创建草稿'}</button></>}>
        <div className="col" style={{ gap: 10 }}>
          <Field label="任务"><select value={promptForm.task} onChange={(e) => setPromptForm({ ...promptForm, task: e.target.value })}>{tasks.map((t) => <option key={t.key} value={t.key}>{TASK_LABEL[t.key] || t.name}（{t.key}）</option>)}</select></Field>
          <div className="form-grid">
            <Field label="Prompt 标识（可选）"><input value={promptForm.prompt_id || ''} onChange={(e) => setPromptForm({ ...promptForm, prompt_id: e.target.value })} placeholder="默认取任务名后缀" /></Field>
            <Field label="版本号（可选）"><input value={promptForm.version || ''} onChange={(e) => setPromptForm({ ...promptForm, version: e.target.value })} placeholder="默认 v1.x-draft" /></Field>
          </div>
          <Field label="System Prompt（至少 10 字）"><textarea rows={5} value={promptForm.system_prompt} onChange={(e) => setPromptForm({ ...promptForm, system_prompt: e.target.value })} placeholder="你是严谨的 A 股研究助手，只能使用给定证据，输出严格 JSON，不编造数据，不给出买卖指令。" /></Field>
          <Field label="User Template（至少 10 字）"><textarea rows={6} value={promptForm.user_template} onChange={(e) => setPromptForm({ ...promptForm, user_template: e.target.value })} placeholder="事件簇：{{cluster_title}} 证据：{{news_json}} 输出 JSON…" /></Field>
          <Field label="变更说明"><input value={promptForm.changelog} onChange={(e) => setPromptForm({ ...promptForm, changelog: e.target.value })} placeholder="说明本版调整目的" /></Field>
        </div>
      </Modal>

      {/* 调用详情 */}
      <Drawer open={!!callDetail} onClose={() => setCallDetail(null)} width={600} title={callDetail ? `调用详情 · ${callDetail.id}` : ''} subtitle={callDetail ? `${callDetail.task} · ${fmt.time(callDetail.created_at)} · ${callDetail.provider_name || callDetail.provider_id} / ${callDetail.model}` : ''}>
        {callDetail && (
          <div className="col" style={{ gap: 10 }}>
            <div className="row wrap" style={{ gap: 6 }}>
              <span className={`vbadge ${(CALL_STATUS[callDetail.status] || [0, 'v-single'])[1]}`}>{(CALL_STATUS[callDetail.status] || [callDetail.status])[0]}</span>
              {callDetail.degraded && <Badge tone="amber">降级</Badge>}{callDetail.cache_hit && <Badge tone="blue">缓存命中</Badge>}
              <span className="badge badge-muted">尝试 {callDetail.attempt}</span><span className="badge badge-muted">提示词 {callDetail.prompt_version}</span><span className="badge badge-muted">操作人 {callDetail.operator}</span>
            </div>
            <div className="col" style={{ gap: 0 }}>
              <KV label="对象">{callDetail.related_object || '—'}</KV>
              <KV label="Trace / Call">{(callDetail.trace_id || '—')} / {callDetail.id}</KV>
              <KV label="延迟 / HTTP">{callDetail.latency_ms} ms / {callDetail.http_status || '—'}</KV>
              <KV label="Tokens / 费用">{(callDetail.prompt_tokens || 0) + (callDetail.completion_tokens || 0)} / ${fmt.num(callDetail.cost || 0, 5)}</KV>
              <KV label="回退来源">{callDetail.fallback_from || '—'}</KV>
            </div>
            {(callDetail.error_code || callDetail.error_message) && <div className="callout danger"><b>{callDetail.error_code}</b> {callDetail.error_message}</div>}
            {(callDetail.validation_errors || []).length > 0 && <div className="callout warn">校验错误：{callDetail.validation_errors.join('；')}</div>}
            <div><div className="bold mb8">输入预览</div><div className="code" style={{ maxHeight: 180 }}>{callDetail.input_preview || '—'}</div></div>
            <div><div className="bold mb8">输出预览</div><div className="code" style={{ maxHeight: 240 }}>{callDetail.output_preview || '—'}</div></div>
            <div className="note">审计记录仅保存预览文本，便于定位问题且避免存储大段原文；敏感凭据不进入此记录。</div>
          </div>
        )}
      </Drawer>
    </div>
  )
}
