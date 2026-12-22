import React, { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Download, Flame, Info, RefreshCw, Sparkles } from 'lucide-react'
import { api, fmt, TIER_LABEL, REGIME_LABEL, NEWS_STATUS } from '../lib/api'
import { useApp } from '../App'
import { useRealtime } from '../lib/rt'
import { Drawer, Modal, Panel, Loading, ErrorBox, Tabs, Badge, Pct, TierBadge, VerifyBadge, ScoreBar, toast, Spinner, Empty, KV } from '../lib/ui'

const TIER_KEYS = ['core', 'watch', 'candidate', 'risk_excluded', 'insufficient_data']
const TRACK_LABEL = { active: '跟踪中', candidate: '候选', exited: '已移出', removed: '已移出', new: '新进' }

export default function HotStocks() {
  const { meta, refreshMeta } = useApp()
  const nav = useNavigate()
  const [ov, setOv] = useState(null)
  const [fd, setFd] = useState({ tier: '', q: '', sector: '', confidence_min: '' })
  const [sig, setSig] = useState(null)
  const [sLoading, setSLoading] = useState(true)
  const [sErr, setSErr] = useState('')
  const [tracking, setTracking] = useState(null)
  const [trackTab, setTrackTab] = useState('active')
  const [ruleOpen, setRuleOpen] = useState(false)
  const [selCode, setSelCode] = useState('')
  const [detail, setDetail] = useState(null)
  const [dLoading, setDLoading] = useState(false)
  const [busy, setBusy] = useState('')

  const loadOv = async () => { try { setOv(await api('/strategy/overview')) } catch (e) { setSErr(e.message) } }
  const loadSig = async (silent = false) => {
    if (!silent) setSLoading(true)
    setSErr('')
    const qs = new URLSearchParams()
    Object.entries(fd).forEach(([k, v]) => { if (v !== '' && v !== null && v !== undefined) qs.set(k, v) })
    try { setSig(await api('/strategy/signals?' + qs.toString())) } catch (e) { setSErr(e.message) } finally { setSLoading(false) }
  }
  const loadTracking = async () => { try { setTracking(await api('/strategy/tracking')) } catch (e) { /* ignore */ } }

  useEffect(() => { loadOv(); loadTracking() }, [])
  useEffect(() => { const t = setTimeout(() => loadSig(), 120); return () => clearTimeout(t) }, [fd.tier, fd.q, fd.sector, fd.confidence_min, meta?.data_mode])

  useRealtime((env) => {
    if (['ranking.updated', 'strategy.updated', 'mode.changed'].includes(env.type)) { loadOv(); loadSig(true); loadTracking() }
  })

  const openDetail = async (code) => {
    setSelCode(code); setDetail(null); setDLoading(true)
    try { setDetail(await api('/strategy/signals/' + code)) } catch (e) { toast(e.message, 'error'); setSelCode(''); } finally { setDLoading(false) }
  }
  const recompute = async () => {
    setBusy('recompute')
    try {
      const res = await api('/strategy/recompute', { method: 'POST', body: { trade_date: '2026-12-22' } })
      toast(`已按当前生效参数重算：${res.signals} 条信号`, 'ok')
      await Promise.all([loadOv(), loadSig(true), loadTracking()])
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const refreshExplain = async () => {
    if (!detail?.signal) return
    setBusy('ai')
    try {
      await api('/ai/explanations/signals/' + detail.signal.code, { method: 'POST', body: {} })
      const d = await api('/strategy/signals/' + detail.signal.code)
      setDetail(d); toast('AI 解释已刷新', 'ok')
    } catch (e) { toast(e.message, 'error') } finally { setBusy('') }
  }
  const exportCsv = async () => {
    try {
      const qs = new URLSearchParams()
      Object.entries(fd).forEach(([k, v]) => { if (v !== '' && v && k !== 'sector') qs.set(k, v) })
      const res = await fetch('/api/v1/strategy/export.csv?' + qs.toString(), { credentials: 'same-origin' })
      if (!res.ok) { let m = '导出失败'; try { m = (await res.json()).error?.message || m } catch (e) { /* ignore */ } throw new Error(m) }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = `hot_stocks_${sig?.trade_date || ''}.csv`; a.click(); URL.revokeObjectURL(url)
      toast('CSV 已导出（含 UTF-8 BOM，可直接用 Excel 打开）', 'ok')
    } catch (e) { toast(e.message, 'error') }
  }

  const live = meta?.data_mode === 'live' || sig?.available === false
  const run = sig?.run || ov?.run
  const items = sig?.items || []
  const counts = sig?.tier_counts || ov?.tier_counts || {}
  const params = ov?.params || {}
  const trackItems = (tracking?.items || []).filter((x) => trackTab === 'all' ? true : x.status === trackTab)
  const sd = detail?.signal

  if (!ov && sLoading) return <Loading height={300} text="加载热门个股策略…" />
  if (!ov && sErr) return <div className="page"><ErrorBox error={sErr} onRetry={loadOv} /></div>

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">
            <Flame size={18} color="#f0b90b" />热门个股策略
            {ov?.active_strategy_version && <span className="badge badge-gold">策略 {ov.active_strategy_version}</span>}
            {run && <span className="badge badge-red">{run.regime_name} · {run.regime}</span>}
            {run?.data_quality?.completeness !== undefined && <span className="badge badge-blue">数据完整度 {fmt.num(run.data_quality.completeness, 1)}%</span>}
          </div>
          <div className="page-sub">{ov?.disclaimer} {run && `本次评分 ${fmt.time(run.as_of)} · ${run.strategy_version} · ${run.session === 'eod' ? '收盘最终' : run.session}`}</div>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={() => { loadOv(); loadSig(); loadTracking() }}><RefreshCw size={12} />刷新</button>
          <button className="btn btn-sm" onClick={() => setRuleOpen(true)}><Info size={12} />策略说明</button>
          <button className="btn btn-sm" onClick={exportCsv} disabled={live}><Download size={12} />导出 CSV</button>
          <button className="btn btn-sm btn-primary" disabled={busy === 'recompute' || live} onClick={recompute}>{busy === 'recompute' ? <Spinner size={12} /> : <RefreshCw size={12} />}重算信号</button>
        </div>
      </div>

      {live && <div className="callout warn">{sig?.note || ov?.note || '真实模式暂不输出正式策略信号，请切回演示模式查看完整六维评分。'}</div>}

      {ov && (
        <div className="stat-row" style={{ gridTemplateColumns: 'repeat(7, minmax(0,1fr))' }}>
          <div className="stat"><div className="stat-label">当前生效版本</div><div className="stat-value gold" style={{ fontSize: 18 }}>{ov.active_strategy_version}</div><div className="stat-sub">参数版本 {ov.active_param_version}</div></div>
          <div className="stat"><div className="stat-label">市场状态</div><div className="stat-value" style={{ fontSize: 18 }}>{run?.regime_name || '—'}</div><div className="stat-sub">{REGIME_LABEL[run?.regime] || ''} · {fmt.num(run?.regime_score, 0)} 分</div></div>
          {TIER_KEYS.slice(0, 5).map((k) => (
            <div key={k} className="stat clickable" onClick={() => setFd({ ...fd, tier: fd.tier === k ? '' : k })} title="点击筛选该层级">
              <div className="stat-label">{TIER_LABEL[k]}</div>
              <div className={`stat-value ${k === 'core' ? 'up' : k === 'watch' ? 'gold' : k === 'risk_excluded' ? 'dangerc' : ''}`}>{counts[k] ?? 0}</div>
              <div className="stat-sub">{fd.tier === k ? '已筛选 · 点击取消' : '只'}</div>
            </div>
          ))}
        </div>
      )}

      {run?.summary?.posture && (
        <div className="callout small">
          <b>当前阶段仓位纪律：</b>核心上限 {run.summary.posture.core_max} 只（置信度门槛 {run.summary.posture.core_conf}）、观察上限 {run.summary.posture.watch_max} 只（门槛 {run.summary.posture.watch_conf}）、风险扣分乘数 ×{run.summary.posture.risk_multiplier}。
          {run.summary.filter_funnel && <> 过滤漏斗：全市场 {run.summary.filter_funnel.universe} → 硬剔除 {run.summary.filter_funnel.hard_excluded} → 可评分 {run.summary.filter_funnel.eligible} → 数据不足 {run.summary.filter_funnel.insufficient_data} → 排名 {run.summary.filter_funnel.ranked}。</>}
          <span className="dim"> 点击上方层级卡片可快速筛选。</span>
        </div>
      )}

      <Panel pad={false} title="热门个股排名" subtitle={`共 ${sig?.total ?? 0} 条${sig?.all_total ? ` / 全部 ${sig.all_total} 条` : ''} · 评分由六维加权后扣除风险分，置信度来自 D/E/V/S/T 五因子`}>
        <div className="panel-body row wrap" style={{ gap: 8 }}>
          <div className="tabs">
            <button className={`tab ${fd.tier === '' ? 'active' : ''}`} onClick={() => setFd({ ...fd, tier: '' })}>全部 <span className="tab-count">{sig?.all_total ?? 0}</span></button>
            {TIER_KEYS.map((k) => <button key={k} className={`tab ${fd.tier === k ? 'active' : ''}`} onClick={() => setFd({ ...fd, tier: k })}>{TIER_LABEL[k]} <span className="tab-count">{counts[k] ?? 0}</span></button>)}
          </div>
          <div className="grow" />
          <input className="search-inline" placeholder="搜索代码 / 名称 / 逻辑" value={fd.q} onChange={(e) => setFd({ ...fd, q: e.target.value })} />
          <select value={fd.sector} onChange={(e) => setFd({ ...fd, sector: e.target.value })} style={{ width: 140 }}>
            <option value="">全部板块</option>{(sig?.sectors || []).map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <select value={fd.confidence_min} onChange={(e) => setFd({ ...fd, confidence_min: e.target.value })} style={{ width: 140 }}>
            <option value="">全部置信度</option><option value="80">≥ 80%</option><option value="65">≥ 65%</option><option value="50">≥ 50%</option><option value="30">≥ 30%</option>
          </select>
        </div>
        {sLoading && !sig ? <Loading /> : sErr && !sig ? <div style={{ padding: 12 }}><ErrorBox error={sErr} onRetry={() => loadSig()} /></div> : (
          <div className="tbl-wrap" style={{ maxHeight: 600 }}>
            <table className="tbl">
              <thead><tr><th style={{ width: 44 }}>排名</th><th>名称</th><th>层级</th><th style={{ width: 150 }}>综合评分</th><th className="r">置信度</th><th className="r">涨跌幅</th><th className="r">连板</th><th>所属板块</th><th>跟踪状态</th><th>核心逻辑</th><th>AI</th></tr></thead>
              <tbody>
                {items.map((s) => (
                  <tr key={s.id} className="clickable" onClick={() => openDetail(s.code)}>
                    <td className="num bold">{s.rank || '—'}</td>
                    <td><div className="name-cell"><span className="bold">{s.stock_name} {s.is_new_entry && <Badge tone="gold">新进</Badge>}</span><small>{s.code} {s.ts_code}</small></div></td>
                    <td><TierBadge tier={s.tier} /></td>
                    <td>
                      <div className="row" style={{ gap: 6 }}><span className="num bold gold" style={{ width: 38 }}>{fmt.num(s.score, 1)}</span><ScoreBar value={s.score} max={100} tone={s.score >= 70 ? '' : s.score < 45 ? 'bad' : 'good'} /></div>
                    </td>
                    <td className="r num">{fmt.num(s.confidence, 1)}%</td>
                    <td className="r"><Pct value={s.stock?.pct_chg} bold /></td>
                    <td className="r num">{s.stock?.board_count || '—'}</td>
                    <td className="small">{s.stock?.sector_name ? <Link to={'/boards/' + s.stock.sector_code} className="blue" onClick={(e) => e.stopPropagation()}>{s.stock.sector_name}</Link> : '—'}</td>
                    <td><span className={`badge ${s.tracking_state === 'active' ? 'badge-green' : s.tracking_state === 'candidate' ? 'badge-muted' : 'badge-blue'}`}>{TRACK_LABEL[s.tracking_state] || s.tracking_state}</span></td>
                    <td className="small muted" style={{ maxWidth: 230, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={(s.key_reasons || []).join('；')}>{(s.key_reasons || []).slice(0, 2).join('；') || '—'}</td>
                    <td>{s.ai_explanation?.text ? <span className={`vbadge ${s.ai_explanation.status === 'ok' && !String(s.ai_explanation.label).includes('降级') ? 'v-ok' : 'v-prov'}`} title={s.ai_explanation.label}>{s.ai_explanation.label || 'AI'}</span> : <span className="dim">—</span>}</td>
                  </tr>
                ))}
                {items.length === 0 && <tr><td colSpan={11} className="tbl-empty">{live ? '真实模式暂不输出正式策略信号' : '当前筛选条件下没有信号'}</td></tr>}
              </tbody>
            </table>
          </div>
        )}
        <div className="panel-body note" style={{ paddingTop: 8 }}>评分为确定性量化结果，AI 仅负责解释与归因文本（无密钥时降级为 Mock/规则模板）；点击任意行查看完整六维拆解、风险扣分、证据链与反证。仅用于研究复盘，不构成投资建议。</div>
      </Panel>

      {!live && (
        <Panel pad={false} title="观察池与跟踪分层" subtitle={tracking?.rules ? `${tracking.rules.enter}；${tracking.rules.exit}` : ''}
          extra={<span className="note">版本 {tracking?.strategy_version || '—'}</span>}>
          <div className="panel-body" style={{ paddingBottom: 6 }}>
            <div className="row wrap" style={{ gap: 8 }}>
              <div className="tabs">
                {[['active', '跟踪中'], ['removed', '已移出'], ['all', '全部']].map(([k, l]) => <button key={k} className={`tab ${trackTab === k ? 'active' : ''}`} onClick={() => setTrackTab(k)}>{l} <span className="tab-count">{k === 'all' ? (tracking?.items || []).length : (tracking?.items || []).filter((x) => x.status === k).length}</span></button>)}
              </div>
              <div className="grow" />
              {tracking?.stats && <span className="note">跟踪中 {tracking.stats.active} · 核心 {tracking.stats.core} · 观察 {tracking.stats.watch} · 已移出 {tracking.stats.removed} · 焦点分 = EMA×0.55 + 连板×0.30 + 跟踪×0.15</span>}
            </div>
          </div>
          <div className="tbl-wrap" style={{ maxHeight: 320 }}>
            <table className="tbl compact">
              <thead><tr><th>名称</th><th>状态</th><th>分层</th><th>首次入池</th><th>最近在池</th><th className="r">跟踪天数</th><th className="r">连板</th><th className="r">走弱连续</th><th className="r">缺席天数</th><th className="r">EMA 评分</th><th className="r">焦点分</th><th>入池原因 / 移出原因</th></tr></thead>
              <tbody>
                {trackItems.map((x) => (
                  <tr key={x.code} className="clickable" onClick={() => nav('/stocks/' + x.code)}>
                    <td><div className="name-cell"><span className="bold">{x.name}</span><small>{x.code}</small></div></td>
                    <td>{x.status === 'active' ? <Badge tone="green">跟踪中</Badge> : <Badge tone="muted">已移出</Badge>}</td>
                    <td>{x.segment === 'core' ? <Badge tone="red">核心</Badge> : x.segment === 'watch' ? <Badge tone="gold">观察</Badge> : <span className="dim">—</span>}</td>
                    <td className="small mono">{x.first_seen}</td><td className="small mono">{x.last_seen}</td>
                    <td className="r num">{x.tracking_days}</td><td className="r num">{x.up_streak_days}</td><td className="r num">{x.weak_streak}</td><td className="r num">{x.missing_days}</td>
                    <td className="r num">{fmt.num(x.score_ema, 1)}</td><td className="r num gold bold">{fmt.num(x.focus_score, 3)}</td>
                    <td className="small muted">{x.status === 'removed' ? `移出：${x.exit_reason || '—'}（${x.exit_date || '—'}）` : `入池：${x.entry_reason === 'rank' ? '排名靠前' : x.entry_reason === 'streak' ? '连板高度' : x.entry_reason}`}</td>
                  </tr>
                ))}
                {trackItems.length === 0 && <tr><td colSpan={12} className="tbl-empty">观察池暂无记录</td></tr>}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      <Modal open={ruleOpen} onClose={() => setRuleOpen(false)} title="策略说明 · 六维评分与阶段纪律" width={760}>
        {ov && (
          <div className="col" style={{ gap: 12 }}>
            <div className="callout info">{ov.disclaimer}</div>
            <div>
              <div className="bold mb8">六维权重（当前生效参数 {ov.active_param_version}）</div>
              <div className="grid g6" style={{ gap: 6 }}>
                {Object.entries(params.weights || {}).map(([k, w]) => (
                  <div key={k} className="stat" style={{ padding: '7px 9px' }}>
                    <div className="stat-label">{ov.dim_labels?.[k] || k}</div>
                    <div className="stat-value gold" style={{ fontSize: 17 }}>{k} · {w}%</div>
                  </div>
                ))}
              </div>
              <div className="note mt8">总分 = clamp(Σ(维度权重 × 维度得分)/100 − 风险扣分 × 风险乘数, 0, 100)。每个维度由 2–4 个子项组成并在组内重新归一化；缺失子项不计入分母，但会降低证据覆盖与置信度。</div>
            </div>
            <div>
              <div className="bold mb8">四层 + 数据不足定义</div>
              <table className="tbl compact"><tbody>{(ov.tier_rules || []).map((r) => <tr key={r.key}><td style={{ width: 90 }}><TierBadge tier={r.key} /></td><td className="small">{r.rule}</td></tr>)}</tbody></table>
            </div>
            <div>
              <div className="bold mb8">市场状态矩阵（因时因势调整名额与门槛）</div>
              <div className="tbl-wrap"><table className="tbl compact">
                <thead><tr><th>阶段</th><th className="r">核心上限</th><th className="r">观察上限</th><th className="r">核心置信度</th><th className="r">观察置信度</th><th className="r">风险乘数</th><th className="r">阈值偏移</th></tr></thead>
                <tbody>{Object.entries(params.regime_matrix || {}).map(([k, m]) => <tr key={k}><td><b>{m.label}</b> <span className="dim mono xsmall">{k}</span></td><td className="r num">{m.core_max}</td><td className="r num">{m.watch_max}</td><td className="r num">{m.core_conf}%</td><td className="r num">{m.watch_conf}%</td><td className="r num">×{m.risk_multiplier}</td><td className="r num">{m.threshold_offset >= 0 ? '+' : ''}{m.threshold_offset}</td></tr>)}</tbody>
              </table></div>
            </div>
            <div>
              <div className="bold mb8">置信度五因子</div>
              <div className="pill-row">{Object.entries(params.confidence_weights || {}).map(([k, w]) => <span key={k} className="badge badge-blue">{ { D: '数据充分度', E: '证据强度', V: '核验状态', S: '信号稳定性', T: '时效性' }[k] } {k} {w}%</span>)}</div>
            </div>
            <div>
              <div className="bold mb8">硬剔除与失效</div>
              <ul className="list-plain small">
                <li>• 硬剔除：停牌、ST、上市不足 {params.thresholds?.min_listing_days ?? 5} 个交易日的新股、行情冲突/单源/不可用、数据过期。</li>
                <li>• 证据覆盖低于 {fmt.num((params.thresholds?.min_evidence_coverage ?? 0.7) * 100, 0)}% 不评分（数据不足层）。</li>
                <li>• 信号有效期：盘中 {params.ttl?.intraday_min ?? 60} 分钟；盘前 {params.ttl?.pre_open ?? '10:00'}；收盘 {params.ttl?.eod ?? 'next_trade_day_10:00'}。</li>
                <li>• 任何权重/阈值变更都必须经「实验 → 样本外门禁 → 审批 → 启用/影子运行」，不能在线直接改写。</li>
              </ul>
            </div>
          </div>
        )}
      </Modal>

      <Drawer open={!!selCode} onClose={() => { setSelCode(''); setDetail(null) }} width={700}
        title={sd ? `${sd.stock_name} · ${sd.code}` : '评分详情'}
        subtitle={sd ? `${TIER_LABEL[sd.tier]} · 排名 ${sd.rank || '—'} · 评分 ${fmt.num(sd.score, 1)} · 置信度 ${fmt.num(sd.confidence, 1)}% · ${sd.strategy_version}` : ''}
        footer={sd ? (
          <>
            <button className="btn" onClick={refreshExplain} disabled={busy === 'ai'}>{busy === 'ai' ? <Spinner size={12} /> : <Sparkles size={12} />}刷新 AI 解释</button>
            <Link className="btn btn-blue" to={'/stocks/' + sd.code} onClick={() => setSelCode('')}>进入个股详情 →</Link>
          </>
        ) : null}>
        {dLoading && <Loading />}
        {sd && (
          <div className="col" style={{ gap: 12 }}>
            <div className="row wrap" style={{ gap: 6 }}>
              <TierBadge tier={sd.tier} />{sd.stock?.status && <VerifyBadge status={sd.stock.status} />}
              <span className="badge badge-muted">{sd.stock?.sector_name}</span>
              {sd.stock?.board_count > 0 && <Badge tone="red">{sd.stock.board_count} 连板</Badge>}
              <span className="badge badge-blue">{TRACK_LABEL[sd.tracking_state] || sd.tracking_state}</span>
              {sd.is_new_entry && <Badge tone="gold">新进</Badge>}
              <span className="note">有效期至 {fmt.time(sd.valid_until)}</span>
            </div>
            {(sd.key_reasons || []).length > 0 && <div className="callout small"><b>核心逻辑：</b>{sd.key_reasons.join('；')}</div>}

            <div className="row wrap" style={{ gap: 8 }}>
              <div className="stat" style={{ flex: '1 1 100px' }}><div className="stat-label">综合评分</div><div className="stat-value gold">{fmt.num(sd.score, 1)}</div></div>
              <div className="stat" style={{ flex: '1 1 100px' }}><div className="stat-label">置信度</div><div className="stat-value">{fmt.num(sd.confidence, 1)}%</div></div>
              <div className="stat" style={{ flex: '1 1 100px' }}><div className="stat-label">风险扣分</div><div className="stat-value dangerc">-{fmt.num(sd.risk_deduction, 1)}</div></div>
              <div className="stat" style={{ flex: '1 1 100px' }}><div className="stat-label">阶段</div><div className="stat-value" style={{ fontSize: 17 }}>{REGIME_LABEL[sd.market_regime] || sd.market_regime}</div></div>
            </div>

            <div>
              <div className="bold mb8">六维评分拆解</div>
              <div className="col" style={{ gap: 6 }}>
                {(sd.score_breakdown?.dimensions || []).map((dm) => (
                  <div key={dm.key} style={{ background: '#0c1320', border: '1px solid var(--line)', borderRadius: 6, padding: '7px 9px' }}>
                    <div className="row" style={{ gap: 8 }}>
                      <span className="badge badge-gold" style={{ width: 22, justifyContent: 'center' }}>{dm.key}</span>
                      <span className="small" style={{ width: 118 }}>{dm.label}</span>
                      <div style={{ flex: 1 }}><ScoreBar value={dm.score} max={100} tone={dm.score >= 70 ? '' : dm.score < 40 ? 'bad' : 'good'} /></div>
                      <span className="num small" style={{ width: 40, textAlign: 'right' }}>{fmt.num(dm.score, 1)}</span>
                      <span className="dim num xsmall" style={{ width: 76, textAlign: 'right' }}>×{dm.weight}% = {fmt.num(dm.weighted, 1)}</span>
                    </div>
                    <div className="row wrap" style={{ marginTop: 5, gap: 4 }}>
                      {(Array.isArray(dm.subitems) ? dm.subitems : Object.entries(dm.subitems || {}).map(([k, v]) => ({ label: k, value: v }))).slice(0, 6).map((it, i) => (
                        <span key={i} className="badge badge-muted" title={it.note || ''}>{it.label || it.key} {it.value !== undefined && typeof it.value !== 'object' ? `：${typeof it.value === 'number' ? fmt.num(it.value, 2) : it.value}` : ''}</span>
                      ))}
                      {(dm.missing || []).map((m, i) => <span key={'m' + i} className="badge badge-amber">缺失：{typeof m === 'string' ? m : (m.label || m.key)}</span>)}
                    </div>
                  </div>
                ))}
              </div>
              <div className="note mt8">{sd.score_breakdown?.formula || ''}</div>
            </div>

            <div className="grid g2" style={{ gap: 10 }}>
              <div>
                <div className="bold mb8">风险扣分（{(sd.risk_flags || []).length}）</div>
                {(sd.risk_flags || []).length === 0 ? <div className="note">无风险扣分项。</div> : <ul className="list-plain">{(sd.risk_flags || []).map((r, i) => <li key={i}><Badge tone={r.severity === '高' ? 'red' : r.severity === '中' ? 'amber' : 'muted'}>{r.severity}</Badge> <b>{r.label}</b> <span className="dangerc num">-{r.points}</span>{r.block_core && <span className="badge badge-red" style={{ marginLeft: 4 }}>禁止核心</span>}<div className="note">{r.evidence}</div></li>)}</ul>}
              </div>
              <div>
                <div className="bold mb8">置信度拆解</div>
                <div className="col" style={{ gap: 5 }}>
                  {Object.entries(sd.confidence_breakdown || {}).map(([k, v]) => (
                    <div key={k} className="row" style={{ gap: 6 }} title={v.note || ''}>
                      <span className="badge badge-blue" style={{ width: 22, justifyContent: 'center' }}>{k}</span>
                      <span className="xsmall" style={{ width: 78 }}>{v.label}</span>
                      <div style={{ flex: 1 }}><ScoreBar value={v.score} max={100} tone="good" /></div>
                      <span className="num xsmall" style={{ width: 74, textAlign: 'right' }}>{fmt.num(v.score, 0)} × {v.weight}%</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            <div>
              <div className="bold mb8">证据链（{(sd.evidence || []).length}）</div>
              <div className="tbl-wrap"><table className="tbl compact">
                <thead><tr><th>类型</th><th>证据与结论</th><th>观测值</th><th>核验</th></tr></thead>
                <tbody>{(sd.evidence || []).map((e, i) => <tr key={i}><td><Badge tone="muted">{e.type_label || e.type}</Badge></td><td><div className="bold">{e.title}</div><div className="note">{e.conclusion}</div></td><td className="num">{e.value === null || e.value === undefined ? '—' : typeof e.value === 'object' ? Object.entries(e.value).map(([k, v]) => `${k}=${v}`).join(' ') : e.value}</td><td>{e.validation ? <VerifyBadge status={e.validation} /> : '—'}</td></tr>)}</tbody>
              </table></div>
            </div>

            {(sd.counter_evidence || []).length > 0 && <div><div className="bold mb8">反证</div><ul className="list-plain">{sd.counter_evidence.map((c, i) => <li key={i} className="small"><span className="warnc">-{c.points} 分</span> {c.text} <span className="dim">（{c.evidence}）</span></li>)}</ul></div>}
            <div><div className="bold mb8">失效条件</div><ul className="list-plain">{(sd.invalidation || []).map((x, i) => <li key={i} className="small">• {x}</li>)}</ul></div>

            <div>
              <div className="bold mb8 row"><Sparkles size={13} />AI 研判解释 <span className="note" style={{ fontWeight: 400 }}>{sd.ai_explanation?.label} · {sd.ai_explanation?.provider} / {sd.ai_explanation?.model} · 提示词 {sd.ai_explanation?.prompt_version}</span></div>
              <div className="callout small" style={{ whiteSpace: 'pre-wrap' }}>{sd.ai_explanation?.text || '暂无 AI 解释。'}</div>
            </div>

            {(detail?.tracking_pool || detail?.history?.length > 0) && (
              <div>
                <div className="bold mb8">跟踪历史</div>
                {detail?.tracking_pool && (
                  <div className="pill-row mb8">
                    <span className="chip static">首次入池 {detail.tracking_pool.first_seen || '—'}</span>
                    <span className="chip static">跟踪 {detail.tracking_pool.tracking_days} 天</span>
                    <span className="chip static">连板 {detail.tracking_pool.up_streak_days}</span>
                    <span className="chip static">EMA {fmt.num(detail.tracking_pool.score_ema, 1)}</span>
                    <span className="chip static">焦点分 {fmt.num(detail.tracking_pool.focus_score, 3)}</span>
                    {detail.tracking_pool.exit_reason && <span className="chip static">移出：{detail.tracking_pool.exit_reason}（{detail.tracking_pool.exit_date}）</span>}
                  </div>
                )}
                <table className="tbl compact"><thead><tr><th>运行</th><th>交易日</th><th>层级</th><th className="r">排名</th><th className="r">评分</th><th className="r">置信度</th><th>阶段</th><th>版本</th></tr></thead>
                  <tbody>{(detail?.history || []).map((h, i) => <tr key={i}><td className="mono xsmall">{h.run_id}</td><td className="mono small">{h.trade_date}</td><td><TierBadge tier={h.tier} /></td><td className="r num">{h.rank}</td><td className="r num">{fmt.num(h.score, 1)}</td><td className="r num">{fmt.num(h.confidence, 1)}%</td><td>{h.regime_name}</td><td className="small">{h.strategy_version}</td></tr>)}</tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </Drawer>
    </div>
  )
}
