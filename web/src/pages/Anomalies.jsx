import React, { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { BellRing, Check, Edit3, EyeOff, RefreshCw, Save, ShieldAlert, Zap } from 'lucide-react'
import { api, fmt, useApi } from '../lib/api'
import { useApp } from '../App'
import { useRealtime } from '../lib/rt'
import { Drawer, Modal, Panel, Loading, ErrorBox, Tabs, Badge, VerifyBadge, Field, Toggle, toast, Empty, Spinner, KV } from '../lib/ui'

const SEV_TONE = { 高: 'red', 中: 'amber', 低: 'blue' }

export default function Anomalies() {
  const { meta } = useApp()
  const { data, loading, error, reload, setData } = useApi('/anomalies')
  const [tab, setTab] = useState('live')
  const [sev, setSev] = useState('')
  const [q, setQ] = useState('')
  const [newIds, setNewIds] = useState(() => new Set())
  const [sel, setSel] = useState(null)
  const [ruleEdit, setRuleEdit] = useState(null)
  const [preview, setPreview] = useState(null)
  const [saving, setSaving] = useState(false)
  const [acting, setActing] = useState('')
  const timer = useRef(null)

  useRealtime((env) => {
    if (meta?.data_mode === 'live') return
    if (env.type === 'anomaly.created') {
      const ev = env.data?.event || env.data
      if (ev && ev.id) {
        setData((d) => {
          if (!d) return d
          if ((d.events || []).some((e) => e.id === ev.id)) return d
          return { ...d, events: [ev, ...d.events], stats: { ...d.stats, total: (d.stats?.total || 0) + 1, verified_active: (d.stats?.verified_active || 0) + 1 } }
        })
        setNewIds((s) => new Set([...s, ev.id]))
        setTimeout(() => setNewIds((s) => { const n = new Set(s); n.delete(ev.id); return n }), 6000)
      }
    } else if (['anomaly.updated', 'anomaly.retracted', 'rule.updated'].includes(env.type)) {
      clearTimeout(timer.current); timer.current = setTimeout(() => reload(), 700)
    }
  })
  useEffect(() => () => clearTimeout(timer.current), [])

  const d = data
  const events = (d?.events || []).filter((e) => (!sev || e.severity === sev) && (!q || `${e.name}${e.code}${e.title}${e.type_label}`.toLowerCase().includes(q.toLowerCase())))
  const rules = d?.rules || []
  const st = d?.stats || {}
  const selEv = sel ? (d?.events || []).find((e) => e.id === sel) : null

  const act = async (ev, action) => {
    setActing(ev.id + action)
    try {
      const res = await api(`/anomalies/events/${ev.id}/ack`, { method: 'POST', body: { action } })
      setData((dd) => dd ? { ...dd, events: dd.events.map((e) => e.id === ev.id ? res.event : e) } : dd)
      toast(action === 'ack' ? '已确认该异动' : '已忽略该异动', 'ok')
      reload()
    } catch (e) { toast(e.message, 'error') } finally { setActing('') }
  }

  const openRule = (r) => { setRuleEdit({ ...r, note: '' }); setPreview(r.preview || null) }
  const runPreview = async () => {
    if (!ruleEdit) return
    try {
      const p = await api(`/anomalies/rules/${ruleEdit.rule_id}/preview`, { method: 'POST', body: { threshold: Number(ruleEdit.threshold), window: ruleEdit.window } })
      setPreview(p)
      setRuleEdit((r) => ({ ...r, preview: p }))
    } catch (e) { toast(e.message, 'error') }
  }
  const saveRule = async () => {
    if (!ruleEdit) return
    setSaving(true)
    try {
      const res = await api(`/anomalies/rules/${ruleEdit.rule_id}/versions`, { method: 'POST', body: { threshold: Number(ruleEdit.threshold), window: ruleEdit.window, severity: ruleEdit.severity, cooldown_s: Number(ruleEdit.cooldown_s), enabled: ruleEdit.enabled, description: ruleEdit.description, note: ruleEdit.note || '阈值/参数调整' } })
      toast(`规则 ${res.rule.rule_id} 已保存为新版本 ${res.rule.version}`, 'ok')
      setRuleEdit(null); reload()
    } catch (e) { toast(e.message, 'error') } finally { setSaving(false) }
  }

  if (loading && !d) return <Loading height={300} text="加载异动中心…" />
  if (error && !d) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">异动触发 <span className="badge badge-blue">{d?.trade_date}</span>{meta?.data_mode === 'demo' && <span className="badge badge-gold">SSE 实时增量</span>}</div>
          <div className="page-sub">{d?.data_note} 盘中每 5 个演示 tick 生成一条增量异动并实时推送到本页与告警铃铛。</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={reload}><RefreshCw size={12} />刷新</button></div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(7, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">事件总数</div><div className="stat-value">{st.total ?? 0}</div></div>
        <div className="stat"><div className="stat-label">有效已验证</div><div className="stat-value okc">{st.verified_active ?? 0}</div></div>
        <div className="stat"><div className="stat-label">待处理</div><div className="stat-value warnc">{st.pending_handle ?? 0}</div></div>
        <div className="stat"><div className="stat-label">冲突 / 撤销</div><div className="stat-value" style={{ fontSize: 18 }}><span className="dangerc">{st.conflict ?? 0}</span> <span className="dim">/</span> <span className="muted">{st.retracted ?? 0}</span></div></div>
        <div className="stat"><div className="stat-label">冷却合并</div><div className="stat-value">{st.merged ?? 0}</div></div>
        <div className="stat"><div className="stat-label">启用规则</div><div className="stat-value">{st.rules_enabled ?? 0} / {st.rules_total ?? 0}</div></div>
        <div className="stat"><div className="stat-label">高 / 中 / 低</div><div className="stat-value" style={{ fontSize: 17 }}><span className="dangerc">{st.by_severity?.['高'] ?? 0}</span> / <span className="warnc">{st.by_severity?.['中'] ?? 0}</span> / <span className="blue">{st.by_severity?.['低'] ?? 0}</span></div></div>
      </div>

      <Tabs tabs={[{ key: 'live', label: '实时异动', count: (d?.events || []).length }, { key: 'rules', label: '规则库', count: rules.length }]} value={tab} onChange={setTab}
        right={tab === 'live' && (
          <div className="row" style={{ gap: 6 }}>
            <input className="search-inline" placeholder="搜索名称 / 类型" value={q} onChange={(e) => setQ(e.target.value)} />
            <div className="tabs">
              {['', '高', '中', '低'].map((s) => <button key={s} className={`tab ${sev === s ? 'active' : ''}`} onClick={() => setSev(s)}>{s || '全部级别'}</button>)}
            </div>
          </div>
        )} />

      {tab === 'live' && (
        <Panel pad={false} title={`异动事件（${events.length}）`} subtitle="点击行查看证据；确认/忽略会写入审计日志与处理记录">
          <div className="tbl-wrap" style={{ maxHeight: 600 }}>
            <table className="tbl">
              <thead><tr><th>时间</th><th>标的</th><th>类型</th><th>方向</th><th>级别</th><th>观测值 / 阈值</th><th>窗口</th><th>状态</th><th>处理</th><th className="r">操作</th></tr></thead>
              <tbody>
                {events.map((e) => {
                  const active = e.state === 'active' && e.status !== 'conflict'
                  return (
                    <tr key={e.id} className={`clickable ${newIds.has(e.id) ? 'row-anim' : ''}`} onClick={() => setSel(e.id)}>
                      <td className="num">{e.event_time || fmt.hm(e.triggered_at)}{newIds.has(e.id) && <Badge tone="gold" className="mt8">NEW</Badge>}</td>
                      <td><div className="name-cell"><span className="bold">{e.name || e.entity_id}</span><small>{e.code || e.entity_id}</small></div></td>
                      <td><span className="badge badge-muted">{e.type_label || e.title}</span><div className="xsmall dim">{e.rule_id}</div></td>
                      <td><span className={e.direction === '拉升' ? 'up' : e.direction === '下跌' ? 'down' : 'muted'}>{e.direction}</span></td>
                      <td><Badge tone={SEV_TONE[e.severity] || 'muted'}>{e.severity}</Badge></td>
                      <td className="num">{e.value !== undefined && e.value !== null ? fmt.num(e.value, 2) : '—'} {e.threshold !== undefined ? <span className="dim">/ {fmt.num(e.threshold, 2)}</span> : null}</td>
                      <td className="mono small">{e.window || '—'}</td>
                      <td>
                        <VerifyBadge status={e.status} />
                        {e.state === 'retracted' && <Badge tone="muted" className="mt8">已撤销</Badge>}
                        {(e.merged_count || 1) > 1 && <Badge tone="purple" className="mt8">合并 ×{e.merged_count}</Badge>}
                      </td>
                      <td className="small">{e.handle_status === 'pending' ? <span className="warnc">待处理</span> : e.handle_status === 'acked' ? <span className="okc">已确认</span> : <span className="muted">已忽略</span>}</td>
                      <td className="r" onClick={(ev) => ev.stopPropagation()}>
                        {active && e.handle_status === 'pending' ? (
                          <div className="row" style={{ justifyContent: 'flex-end', gap: 4 }}>
                            <button className="btn btn-xs btn-ok" disabled={!!acting} onClick={() => act(e, 'ack')}>{acting === e.id + 'ack' ? <Spinner size={10} /> : <Check size={11} />}确认</button>
                            <button className="btn btn-xs" disabled={!!acting} onClick={() => act(e, 'ignore')}><EyeOff size={11} />忽略</button>
                          </div>
                        ) : <span className="dim small">—</span>}
                      </td>
                    </tr>
                  )
                })}
                {events.length === 0 && <tr><td colSpan={10} className="tbl-empty">没有符合条件的异动事件</td></tr>}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      {tab === 'rules' && (
        <Panel pad={false} title={`异动规则库（${rules.length}）`} subtitle="修改阈值不会覆盖旧规则：保存即生成新版本并记录历史，旧版本自动停用">
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>规则</th><th>类型</th><th>类别 / 范围</th><th className="r">阈值</th><th>窗口</th><th className="r">冷却</th><th>级别</th><th>状态</th><th>版本</th><th>更新时间</th><th className="r">操作</th></tr></thead>
              <tbody>
                {rules.map((r) => (
                  <tr key={r.id}>
                    <td><div className="name-cell"><span className="bold">{r.rule_id} · {r.name}</span><small>{r.description}</small></div></td>
                    <td className="small">{r.type_label}</td>
                    <td className="small">{r.category}<div className="xsmall dim">{r.scope} · {r.session}</div></td>
                    <td className="r num bold">{r.threshold}{r.threshold_unit}</td>
                    <td className="mono small">{r.window}</td>
                    <td className="r num">{r.cooldown_s}s</td>
                    <td><Badge tone={SEV_TONE[r.severity] || 'muted'}>{r.severity}</Badge></td>
                    <td>{r.enabled ? <Badge tone="green">启用</Badge> : <Badge tone="muted">停用</Badge>}{r.active ? <div className="xsmall dim">当前生效</div> : <div className="xsmall warnc">历史版本</div>}</td>
                    <td className="num">{r.version}</td>
                    <td className="small">{fmt.time(r.updated_at)}<div className="xsmall dim">{r.updated_by}</div></td>
                    <td className="r"><button className="btn btn-xs" onClick={() => openRule(r)}><Edit3 size={11} />编辑</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      <Drawer open={!!selEv} onClose={() => setSel(null)} width={560}
        title={selEv ? `${selEv.name || selEv.entity_id} · ${selEv.type_label || '异动'}` : ''}
        subtitle={selEv ? `${selEv.id} · 规则 ${selEv.rule_id} v${selEv.rule_version || ''} · 触发 ${fmt.time(selEv.triggered_at)}` : ''}
        footer={selEv && selEv.state === 'active' && selEv.handle_status === 'pending' ? (
          <>
            <button className="btn" disabled={!!acting} onClick={() => act(selEv, 'ignore')}><EyeOff size={13} />忽略</button>
            <button className="btn btn-ok" disabled={!!acting} onClick={() => act(selEv, 'ack')}><Check size={13} />确认已知悉</button>
          </>
        ) : null}>
        {selEv && (
          <div className="col" style={{ gap: 10 }}>
            {newIds.has(selEv.id) && <div className="callout gold">实时增量事件（由 SSE 推送）</div>}
            {selEv.state === 'retracted' && <div className="callout warn">该事件已撤销：{selEv.retract_reason || '源数据修订或冲突导致撤销'}。撤销后不再计入有效异动。</div>}
            {selEv.status === 'conflict' && <div className="callout danger">数据冲突：主辅源在触发点不一致，事件标记为冲突，不触发排名加分。</div>}
            <div className="callout">{selEv.description || selEv.title}</div>
            <div className="col" style={{ gap: 0 }}>
              <KV label="方向 / 级别"><span>{selEv.direction} · <Badge tone={SEV_TONE[selEv.severity] || 'muted'}>{selEv.severity}</Badge></span></KV>
              <KV label="观测值 / 阈值"><span className="num">{selEv.value ?? '—'} / {selEv.threshold ?? '—'} {selEv.threshold !== undefined ? '%' : ''}</span></KV>
              <KV label="窗口 / 来源"><span>{selEv.window || '—'} · {selEv.source_type || '—'}</span></KV>
              <KV label="策略标签">{selEv.strategy_tag || '—'}</KV>
              <KV label="冷却 / 合并"><span>合并 ×{selEv.merged_count || 1}{selEv.cooldown_until ? ` · 冷却至 ${fmt.time(selEv.cooldown_until)}` : ''}</span></KV>
              <KV label="处理状态">{selEv.handle_status === 'pending' ? '待处理' : selEv.handle_status === 'acked' ? '已确认' : '已忽略'}</KV>
              <KV label="核验状态"><VerifyBadge status={selEv.status} /></KV>
            </div>
            {selEv.related_news_id && <div className="callout info">关联资讯：<Link className="gold" to={'/news-chains?news=' + selEv.related_news_id}>{selEv.related_news_id}</Link></div>}
            {selEv.code && <Link to={'/stocks/' + selEv.code} className="btn btn-sm btn-blue">进入个股详情 →</Link>}
            <div>
              <div className="bold mb8">证据</div>
              <div className="code">{JSON.stringify(selEv.evidence || {}, null, 2)}</div>
            </div>
            <div className="note">异动只提示“发生了什么”，不直接构成买卖建议；评分体系会结合核验状态、板块共振与风险项综合判断。</div>
          </div>
        )}
      </Drawer>

      <Modal open={!!ruleEdit} onClose={() => !saving && setRuleEdit(null)} title={ruleEdit ? `编辑规则 ${ruleEdit.rule_id} · ${ruleEdit.name}` : ''} width={640}
        footer={<>
          <button className="btn" disabled={saving} onClick={() => setRuleEdit(null)}>取消</button>
          <button className="btn btn-blue" onClick={runPreview}><Zap size={13} />阈值影响预览</button>
          <button className="btn btn-primary" disabled={saving} onClick={saveRule}>{saving ? <Spinner /> : <Save size={13} />}保存为新版本</button>
        </>}>
        {ruleEdit && (
          <div className="col" style={{ gap: 10 }}>
            <div className="callout info">当前版本 <b>{ruleEdit.version}</b>：保存后将生成 <b>{ruleEdit.version.replace(/(\d+)$/, (m) => String(Number(m) + 1))}</b>，旧版本自动停用但保留历史；本操作需要「规则管理」权限。</div>
            <div className="form-grid">
              <Field label="阈值"><input type="number" step="0.1" value={ruleEdit.threshold} onChange={(e) => setRuleEdit({ ...ruleEdit, threshold: e.target.value })} /></Field>
              <Field label="级别"><select value={ruleEdit.severity} onChange={(e) => setRuleEdit({ ...ruleEdit, severity: e.target.value })}><option>高</option><option>中</option><option>低</option></select></Field>
              <Field label="窗口"><select value={ruleEdit.window} onChange={(e) => setRuleEdit({ ...ruleEdit, window: e.target.value })}>{['1m', '3m', '5m', '15m', '1h', '当日'].map((w) => <option key={w}>{w}</option>)}</select></Field>
              <Field label="冷却时间（秒）"><input type="number" value={ruleEdit.cooldown_s} onChange={(e) => setRuleEdit({ ...ruleEdit, cooldown_s: e.target.value })} /></Field>
              <div className="full"><Field label="描述"><input value={ruleEdit.description} onChange={(e) => setRuleEdit({ ...ruleEdit, description: e.target.value })} /></Field></div>
              <div className="full"><Field label="变更说明"><input value={ruleEdit.note} onChange={(e) => setRuleEdit({ ...ruleEdit, note: e.target.value })} placeholder="例如：跟随龙头数量增加，收紧阈值减少噪音" /></Field></div>
              <div className="full row"><Toggle checked={!!ruleEdit.enabled} onChange={(v) => setRuleEdit({ ...ruleEdit, enabled: v })} label={ruleEdit.enabled ? '启用该规则' : '停用该规则'} /></div>
            </div>
            {preview && (
              <div className="callout">
                <div className="row between"><b>阈值影响预览</b><span className="badge badge-gold">预计触发约 {preview.estimated_triggers} 次</span></div>
                <div className="note mt8">{preview.note}</div>
                {preview.sample?.length > 0 && (
                  <div className="pill-row mt8">{preview.sample.map((s, i) => <span key={i} className="badge badge-muted">{s.name} {s.time} {fmt.sign(s.change, 2)}pp @ {fmt.num(s.price)}</span>)}</div>
                )}
              </div>
            )}
            <div className="note">预览为确定性回放估算，用于比较阈值松紧；实际触发还受冷却合并、数据核验与演练场景影响。</div>
          </div>
        )}
      </Modal>
    </div>
  )
}
