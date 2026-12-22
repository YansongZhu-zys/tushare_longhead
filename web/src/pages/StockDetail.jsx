import React, { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Brain, Plus, RefreshCw, Sparkles, Star, Trash2, Activity } from 'lucide-react'
import { api, fmt, useApi, CHAIN_STATUS, NEWS_STATUS, TIER_LABEL } from '../lib/api'
import { useApp } from '../App'
import { Chart, Panel, Loading, ErrorBox, VerifyBadge, Badge, Pct, TierBadge, Tabs, toast, KV, ScoreBar, Spinner } from '../lib/ui'
import { minuteOption, ValidationsTable } from './IndexDetail'

function klineOption(kline) {
  const dates = kline.map((k) => k.date)
  const ohlc = kline.map((k) => [k.open, k.close, k.low, k.high])
  return {
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' }, backgroundColor: 'rgba(13,19,31,0.96)', borderColor: '#2a364d', textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (ps) => { const k = kline[ps[0].dataIndex]; return `<b>${k.date}</b><br/>开 ${fmt.num(k.open)} 收 ${fmt.num(k.close)}<br/>高 ${fmt.num(k.high)} 低 ${fmt.num(k.low)}<br/>涨跌 ${fmt.pct(k.pct_chg)}${k.is_limit_up ? ' · 涨停' : ''}` } },
    grid: [{ left: 50, right: 16, top: 14, height: '58%' }, { left: 50, right: 16, top: '74%', height: '16%' }],
    xAxis: [
      { type: 'category', data: dates, gridIndex: 0, axisLine: { lineStyle: { color: '#2a364d' } }, axisLabel: { show: false }, axisTick: { show: false } },
      { type: 'category', data: dates, gridIndex: 1, axisLine: { lineStyle: { color: '#2a364d' } }, axisLabel: { color: '#8b9bb4', fontSize: 10, interval: Math.max(1, Math.floor(dates.length / 6)) }, axisTick: { show: false } },
    ],
    yAxis: [
      { scale: true, gridIndex: 0, axisLabel: { color: '#8b9bb4', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(42,54,77,0.4)', type: 'dashed' } } },
      { scale: true, gridIndex: 1, axisLabel: { show: false }, splitLine: { show: false }, splitNumber: 2 },
    ],
    series: [
      { type: 'candlestick', data: ohlc, xAxisIndex: 0, yAxisIndex: 0,
        itemStyle: { color: '#f5455c', color0: '#1fc08a', borderColor: '#f5455c', borderColor0: '#1fc08a' },
        markPoint: { symbolSize: 34, label: { fontSize: 9, color: '#fff' }, data: kline.map((k, i) => k.is_limit_up ? { name: '涨停', value: '停', coord: [i, k.high], itemStyle: { color: '#f0b90b' } } : null).filter(Boolean).slice(-6) } },
      { type: 'bar', data: kline.map((k) => ({ value: k.volume, itemStyle: { color: (k.pct_chg || 0) >= 0 ? 'rgba(245,69,92,0.65)' : 'rgba(31,192,138,0.65)' } })), xAxisIndex: 1, yAxisIndex: 1 },
    ],
  }
}

function Breakdown({ sig }) {
  const sb = sig.score_breakdown || {}
  const dims = sb.dimensions || []
  const conf = sig.confidence_breakdown || {}
  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="row wrap" style={{ gap: 10 }}>
        <div className="stat" style={{ flex: '1 1 120px' }}><div className="stat-label">综合评分</div><div className="stat-value gold">{fmt.num(sig.score, 1)}</div><div className="stat-sub">排名第 {sig.rank} · {TIER_LABEL[sig.tier]}</div></div>
        <div className="stat" style={{ flex: '1 1 120px' }}><div className="stat-label">置信度</div><div className="stat-value">{fmt.num(sig.confidence, 1)}%</div><div className="stat-sub">{sig.tracking_state === 'active' ? '观察池跟踪中' : sig.tracking_state}</div></div>
        <div className="stat" style={{ flex: '1 1 120px' }}><div className="stat-label">风险扣分</div><div className="stat-value dangerc">-{fmt.num(sig.risk_deduction, 1)}</div><div className="stat-sub">风险乘数 {fmt.num((sb.risk_multiplier ?? 1) * 100, 0)}%</div></div>
        <div className="stat" style={{ flex: '1 1 200px' }}><div className="stat-label">有效期</div><div className="stat-value" style={{ fontSize: 14, paddingTop: 6 }}>{fmt.time(sig.valid_until)}</div><div className="stat-sub">信号时间 {fmt.time(sig.signal_time)}</div></div>
      </div>

      <div className="callout small">{sb.formula || '总分 = clamp(Σ(维度权重 × 维度得分)/100 − 风险扣分, 0, 100)'}</div>

      <div className="col" style={{ gap: 8 }}>
        {dims.map((dm) => (
          <div key={dm.key} style={{ background: '#0c1320', border: '1px solid var(--line)', borderRadius: 7, padding: '8px 10px' }}>
            <div className="row" style={{ gap: 8 }}>
              <span className="badge badge-gold" style={{ width: 22, justifyContent: 'center' }}>{dm.key}</span>
              <span className="bold" style={{ width: 120 }}>{dm.label}</span>
              <div style={{ flex: 1 }}><ScoreBar value={dm.score} max={100} tone={dm.score >= 70 ? '' : dm.score < 40 ? 'bad' : 'good'} /></div>
              <span className="num" style={{ width: 44, textAlign: 'right' }}>{fmt.num(dm.score, 1)}</span>
              <span className="dim num xsmall" style={{ width: 66, textAlign: 'right' }}>×{dm.weight}% = {fmt.num(dm.weighted, 1)}</span>
            </div>
            <div className="row wrap" style={{ marginTop: 6, gap: 5 }}>
              {(Array.isArray(dm.subitems) ? dm.subitems : Object.entries(dm.subitems || {}).map(([k, v]) => ({ label: k, value: v }))).map((it, idx) => {
                const label = it.label || it.name || (it.key || '')
                const val = it.value ?? it.score ?? it.raw ?? ''
                return <span key={idx} className="badge badge-muted" title={it.note || it.desc || ''}>{label}{it.weight !== undefined ? ` ${it.weight}%` : ''}{val !== '' ? `：${typeof val === 'number' ? fmt.num(val, 2) : typeof val === 'object' ? JSON.stringify(val) : val}` : ''}</span>
              })}
              {(dm.missing || []).map((m, idx) => <span key={'m' + idx} className="badge badge-amber">缺失：{typeof m === 'string' ? m : (m.label || m.key)}</span>)}
              <span className="xsmall dim">覆盖 {fmt.num((dm.coverage ?? 1) * 100, 0)}%</span>
            </div>
          </div>
        ))}
      </div>

      <div className="grid g2" style={{ gap: 10 }}>
        <div>
          <div className="bold mb8">风险扣分与反证</div>
          {(sig.risk_flags || []).length === 0 ? <div className="note">无触发风险项。</div> : (
            <ul className="list-plain">
              {(sig.risk_flags || []).map((r, i) => (
                <li key={i}><div className="row" style={{ alignItems: 'flex-start' }}><Badge tone={r.severity === '高' ? 'red' : r.severity === '中' ? 'amber' : 'muted'}>{r.severity || '风险'}</Badge><div className="grow"><b>{r.label}</b> <span className="dangerc num">-{r.points}</span>{r.block_core && <span className="badge badge-red" style={{ marginLeft: 4 }}>禁止核心</span>}<div className="note">{r.evidence}</div></div></div></li>
              ))}
            </ul>
          )}
          {(sig.counter_evidence || []).length > 0 && (
            <>
              <div className="bold mb8 mt12">反证</div>
              <ul className="list-plain">{(sig.counter_evidence || []).map((c, i) => <li key={i}><span className="warnc">-{c.points} 分</span> {c.text} <span className="dim">（{c.evidence}）</span></li>)}</ul>
            </>
          )}
        </div>
        <div>
          <div className="bold mb8">置信度拆解 D / E / V / S / T</div>
          <div className="col" style={{ gap: 6 }}>
            {Object.entries(conf).map(([k, v]) => (
              <div key={k} className="row" style={{ gap: 8 }} title={v.note || ''}>
                <span className="badge badge-blue" style={{ width: 24, justifyContent: 'center' }}>{k}</span>
                <span className="small" style={{ width: 92 }}>{v.label}</span>
                <div style={{ flex: 1 }}><ScoreBar value={v.score} max={100} tone="good" /></div>
                <span className="num xsmall" style={{ width: 86, textAlign: 'right' }}>{fmt.num(v.score, 1)} × {v.weight}%</span>
              </div>
            ))}
          </div>
          <div className="note mt8">置信度 = D 数据充分度 35% + E 证据强度 25% + V 核验状态 20% + S 信号稳定性 10% + T 时效性 10%。</div>
        </div>
      </div>

      <div>
        <div className="bold mb8">证据链（{sig.evidence?.length || 0}）</div>
        <div className="tbl-wrap">
          <table className="tbl compact">
            <thead><tr><th>类型</th><th>证据与结论</th><th>观测值</th><th>来源 / 核验</th><th>作用</th></tr></thead>
            <tbody>
              {(sig.evidence || []).map((e, i) => (
                <tr key={i}>
                  <td><Badge tone={e.type === 'risk' ? 'red' : e.type === 'catalyst' ? 'gold' : e.type === 'fund' ? 'blue' : 'muted'}>{e.type_label || e.type}</Badge></td>
                  <td><div className="bold">{e.title}</div><div className="note">{e.conclusion}</div></td>
                  <td className="num">{e.value === null || e.value === undefined ? '—' : typeof e.value === 'object' ? Object.entries(e.value).map(([k, v]) => `${k}=${v}`).join(' ') : e.value}</td>
                  <td className="small">{(e.sources || []).join(' / ') || '—'}{e.validation && <div className="mt8" style={{ marginTop: 2 }}><VerifyBadge status={e.validation} /></div>}</td>
                  <td className="small">{e.impact || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="grid g2" style={{ gap: 10 }}>
        <div>
          <div className="bold mb8">失效条件</div>
          <ul className="list-plain">{(sig.invalidation || []).map((x, i) => <li key={i} className="small">• {x}</li>)}</ul>
          {(sig.missing_data || []).length > 0 && <><div className="bold mb8 mt12">缺失数据</div><div className="pill-row">{(sig.missing_data || []).map((m, i) => <span key={i} className="badge badge-amber">{typeof m === 'string' ? m : (m.label || m.field || JSON.stringify(m))}</span>)}</div></>}
        </div>
        <div>
          <div className="bold mb8 row"><Brain size={13} />AI 研判解释 <span className="note" style={{ fontWeight: 400 }}>{sig.ai_explanation?.label || ''} · {sig.ai_explanation?.model || ''}</span></div>
          <div className="callout small" style={{ whiteSpace: 'pre-wrap' }}>{sig.ai_explanation?.text || '暂无 AI 解释。'}</div>
          <div className="note mt8">AI 仅基于确定性评分与证据生成解释，不参与数值计算；无密钥时使用演示 Mock / 规则模板降级。</div>
        </div>
      </div>
    </div>
  )
}

export default function StockDetail() {
  const { code } = useParams()
  const nav = useNavigate()
  const { meta } = useApp()
  const { data, loading, error, reload } = useApi('/stocks/' + encodeURIComponent(code))
  const [tab, setTab] = useState('minute')
  const [busy, setBusy] = useState(false)
  const [watchBusy, setWatchBusy] = useState(false)
  const [explainBusy, setExplainBusy] = useState(false)

  const stock = data?.stock || {}
  const quote = data?.quote || {}
  const sig = data?.signal
  const inWatch = meta?.data_mode === 'demo' ? (meta?.watch_codes || []).includes(stock.code || code) : false
  const minuteOpt = useMemo(() => (data?.minute_bars?.length ? minuteOption(data.minute_bars, quote.prev_close, { name: stock.name }) : null), [data])
  const klineOpt = useMemo(() => (data?.daily_kline?.length ? klineOption(data.daily_kline) : null), [data])

  if (loading && !data) return <Loading height={300} text="加载个股详情…" />
  if (error && !data) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>
  const cls = fmt.pctClass(quote.pct_chg)
  const gaps = (data?.minute_bars || []).filter((b) => b.status && b.status !== 'ok')

  const toggleWatch = async () => {
    setWatchBusy(true)
    try {
      if (inWatch) { await api('/watchlist/' + stock.code, { method: 'DELETE' }); toast('已移出自选', 'ok') } else { await api('/watchlist/' + stock.code, { method: 'POST', body: {} }); toast('已加入自选', 'ok') }
      await reload()
    } catch (e) { toast(e.message, 'error') } finally { setWatchBusy(false) }
  }
  const explain = async () => {
    if (!sig) return
    setExplainBusy(true)
    try {
      const res = await api('/ai/explanations/signals/' + sig.code, { method: 'POST', body: {} })
      toast(`AI 解释已更新（${res.ai?.label || '完成'}）`, 'ok')
      reload()
    } catch (e) { toast(e.message, 'error') } finally { setExplainBusy(false) }
  }

  const tabs = [
    { key: 'minute', label: '分时走势' },
    { key: 'kline', label: '日 K 线' },
    { key: 'score', label: '评分与证据', count: sig ? undefined : 0 },
    { key: 'lhb', label: '龙虎榜与核验' },
    { key: 'news', label: '资讯 · 因果链 · 异动' },
  ]

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">
            <button className="btn btn-sm btn-ghost" onClick={() => nav(-1)}><ArrowLeft size={13} />返回</button>
            {stock.name} <span className="dim mono small">{stock.ts_code || code}</span>
            <VerifyBadge status={quote.status} />
            {sig && <TierBadge tier={sig.tier} />}
            {quote.sector_code && <Link to={'/boards/' + quote.sector_code} className="badge badge-blue">{quote.sector_name} →</Link>}
            {(stock.tags || []).map((t) => <span key={t} className="badge badge-gold">{t}</span>)}
          </div>
          <div className="page-sub">{stock.description || `${stock.industry || ''} · ${stock.board || ''}`}{quote.note ? ` · ${quote.note}` : ''}{data.data_note ? ` · ${data.data_note}` : ''}</div>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={reload}><RefreshCw size={12} />刷新</button>
          <Link to={`/intraday-linkage?main=stock:${stock.code || code}`} className="btn btn-sm btn-blue"><Activity size={12} />分时联动</Link>
          <button className="btn btn-sm" disabled={watchBusy} onClick={toggleWatch}>{inWatch ? <Trash2 size={12} /> : <Star size={12} />}{inWatch ? '移出自选' : '加自选'}</button>
        </div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(8, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">最新价</div><div className={`stat-value ${cls}`}>{fmt.num(quote.price)}</div><div className="stat-sub"><Pct value={quote.pct_chg} bold /></div></div>
        <div className="stat"><div className="stat-label">今开 / 昨收</div><div className="stat-value" style={{ fontSize: 16 }}>{fmt.num(quote.open)}</div><div className="stat-sub">昨收 {fmt.num(quote.prev_close)}</div></div>
        <div className="stat"><div className="stat-label">最高 / 最低</div><div className="stat-value" style={{ fontSize: 16 }}><span className="up">{fmt.num(quote.high)}</span> / <span className="down">{fmt.num(quote.low)}</span></div><div className="stat-sub">振幅 {fmt.num(quote.amplitude, 2)}%</div></div>
        <div className="stat"><div className="stat-label">成交额</div><div className="stat-value" style={{ fontSize: 16 }}>{fmt.amount(quote.amount)}</div><div className="stat-sub">量比 {fmt.num(quote.volume_ratio, 2)}</div></div>
        <div className="stat"><div className="stat-label">换手率</div><div className="stat-value" style={{ fontSize: 16 }}>{fmt.num(quote.turnover, 2)}%</div><div className="stat-sub">涨速 {fmt.num(quote.speed, 2)}</div></div>
        <div className="stat"><div className="stat-label">涨跌停状态</div><div className="stat-value" style={{ fontSize: 15, paddingTop: 5 }}>{quote.limit_state === 'sealed' ? <span className="up">{quote.board_count || 1} 连板封板</span> : quote.limit_state === 'broken' ? <span className="warnc">炸板</span> : quote.limit_state === 'limit_down' ? <span className="down">跌停</span> : quote.is_suspended ? <span className="muted">停牌</span> : '正常交易'}</div><div className="stat-sub">首封 {quote.first_limit_time || '—'} · 开板 {quote.open_times ?? 0} 次</div></div>
        <div className="stat"><div className="stat-label">封单额</div><div className="stat-value" style={{ fontSize: 16 }}>{quote.limit_state === 'sealed' ? fmt.amount(quote.seal_amount) : '—'}</div><div className="stat-sub">总市值 {fmt.amount(stock.total_mv)}</div></div>
        <div className="stat"><div className="stat-label">数据时点</div><div className="stat-value" style={{ fontSize: 15, paddingTop: 5 }}>{fmt.time(quote.as_of)}</div><div className="stat-sub">主源 {typeof quote.source_a === 'object' ? (quote.source_a?.source || '—') : (quote.source_a || '—')}</div></div>
      </div>

      <Tabs tabs={tabs} value={tab} onChange={setTab}
        right={sig ? <span className="note">信号 {sig.strategy_version} · {fmt.time(sig.as_of)} · {sig.confidence !== undefined ? `置信度 ${fmt.num(sig.confidence, 1)}%` : ''}</span> : <span className="note">{data.data_note || '真实模式暂不输出正式策略信号'}</span>} />

      {tab === 'minute' && (
        <div className="grid g-3-2">
          <Panel title={`分时走势 · ${stock.name}`} subtitle={`${data.minute_bars?.length || 0} 个时点`}
            extra={<div className="legend"><span><i style={{ background: cls === 'up' ? '#f5455c' : '#1fc08a' }} />价格</span><span><i style={{ background: '#f0b90b' }} />均价</span></div>}>
            {minuteOpt ? <Chart option={minuteOpt} height={330} /> : <div className="note">暂无分时数据（真实模式分时覆盖涨停池与自选股，待接入分钟级源）。</div>}
            {gaps.length > 0 && <div className="callout warn mt8">分时数据质量提示：{gaps.length} 个时点存在缺口或冲突（{gaps.slice(0, 6).map((g) => `${g.time}${g.status === 'conflict' ? ' 冲突' : ' 缺失'}`).join('、')}{gaps.length > 6 ? ' …' : ''}），缺口不参与分时联动相关系数计算。</div>}
          </Panel>
          <Panel title="关键价位与状态">
            <div className="col" style={{ gap: 2 }}>
              <KV label="涨停价"><span className="up num">{fmt.num(quote.limit_up)}</span></KV>
              <KV label="跌停价"><span className="down num">{fmt.num(quote.limit_down)}</span></KV>
              <KV label="买一 / 卖一"><span className="num">{fmt.num(quote.bid1)} / {fmt.num(quote.ask1)}</span></KV>
              <KV label="连板高度">{quote.board_count ? `${quote.board_count} 板` : '—'}</KV>
              <KV label="涨跌停 / 停牌"><span>{quote.is_st ? 'ST ' : ''}{quote.is_new ? '次新 ' : ''}{quote.is_suspended ? '停牌' : '正常'}</span></KV>
              <KV label="行业 / 板块">{stock.industry} / {stock.sector_name}</KV>
              <KV label="上市日期">{stock.list_date || '—'}</KV>
              <KV label="风险提示">{(stock.risk_notes || []).join('；') || '无'}</KV>
            </div>
            {quote.note && <div className="callout warn mt8">{quote.note}</div>}
            <div className="note mt8">核验状态：<VerifyBadge status={quote.status} />。数据核验逐字段记录见「龙虎榜与核验」页签。</div>
          </Panel>
        </div>
      )}

      {tab === 'kline' && (
        <Panel title={`日 K 线 · 近 ${data.daily_kline?.length || 0} 个交易日`} subtitle="红涨绿跌；金色标记为涨停日">
          {klineOpt ? <Chart option={klineOpt} height={420} /> : <div className="note">暂无日线数据（真实模式日线仅覆盖自选与涨停池部分标的）。</div>}
        </Panel>
      )}

      {tab === 'score' && (
        sig ? (
          <Panel title="六维评分 · 风险扣分 · 证据链 · 置信度" extra={<button className="btn btn-xs btn-blue" disabled={explainBusy} onClick={explain}>{explainBusy ? <Spinner size={11} /> : <Sparkles size={11} />}刷新 AI 解释</button>}>
            <Breakdown sig={sig} />
          </Panel>
        ) : (
          <Panel title="评分与证据">
            <div className="callout warn">{data.data_note || '真实模式暂不输出正式策略信号：当前真实数据仅覆盖自选与涨跌停股，且龙虎榜/板块为单源，无法满足六维评分的数据与核验门槛。请切回演示模式查看完整评分示例。'}</div>
          </Panel>
        )
      )}

      {tab === 'lhb' && (
        <div className="col" style={{ gap: 12 }}>
          <Panel title="龙虎榜记录" subtitle={`${(data.lhb_records || []).length} 条`}>
            {(data.lhb_records || []).length === 0 ? <div className="note">该标的当日无龙虎榜记录。</div> : (
              <div className="tbl-wrap">
                <table className="tbl compact">
                  <thead><tr><th>上榜原因</th><th className="r">买入额</th><th className="r">卖出额</th><th className="r">净额</th><th className="r">机构净额</th><th>版本</th><th>核验</th></tr></thead>
                  <tbody>
                    {(data.lhb_records || []).map((r) => (
                      <tr key={r.id}>
                        <td><div className="name-cell"><span>{r.reason}</span><small>{r.reason_code}</small></div></td>
                        <td className="r num">{fmt.amount(r.buy_amount)}</td>
                        <td className="r num">{fmt.amount(r.sell_amount)}</td>
                        <td className={`r num bold ${fmt.pctClass(r.net_amount)}`}>{fmt.amount(r.net_amount)}</td>
                        <td className={`r num ${fmt.pctClass(r.inst_net)}`}>{fmt.amount(r.inst_net)}</td>
                        <td><span className={`vbadge ${r.version === 'final' ? 'v-ok' : 'v-prov'}`}>{r.version === 'final' ? '最终版' : '临时版'}</span>{r.notes && <div className="xsmall warnc">{r.notes}</div>}</td>
                        <td><VerifyBadge status={r.status} />{r.revision && r.revision.changed?.length > 0 && <div className="xsmall dim">修订：{(r.revision.changed || []).join('、')}</div>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="note mt8">龙虎榜完整席位、修订对比与冲突说明见 <Link to="/dragon-tiger" className="gold">龙虎榜页</Link>。</div>
          </Panel>
          <Panel title="双源核验记录" subtitle="主源 A vs 辅源 B 逐字段对比">
            <ValidationsTable rows={data.validations} />
          </Panel>
          <Panel title="同板块对比" subtitle={`${stock.sector_name || ''} · 用于判断相对强弱`} pad={false}>
            {(data.peers || []).length === 0 ? <div className="note" style={{ padding: 12 }}>暂无同板块对比样本。</div> : (
              <div className="tbl-wrap">
                <table className="tbl compact">
                  <thead><tr><th>名称</th><th className="r">现价</th><th className="r">涨跌幅</th><th className="r">连板</th><th>核验</th></tr></thead>
                  <tbody>
                    {(data.peers || []).map((p) => (
                      <tr key={p.code} className="clickable" onClick={() => nav('/stocks/' + p.code)}>
                        <td><div className="name-cell"><span>{p.name}</span><small>{p.code}</small></div></td>
                        <td className="r num">{fmt.num(p.price)}</td>
                        <td className="r"><Pct value={p.pct_chg} /></td>
                        <td className="r num">{p.board_count || '—'}</td>
                        <td><VerifyBadge status={p.status} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>
      )}

      {tab === 'news' && (
        <div className="grid g2">
          <Panel title="相关资讯" subtitle={`${(data.news || []).length} 条`}>
            {(data.news || []).length === 0 ? <div className="note">暂无相关资讯{meta?.data_mode === 'live' ? '（真实模式资讯待配置：MCP news 接口无权限）' : ''}。</div> : (
              <ul className="list-plain">
                {(data.news || []).map((n) => {
                  const st = NEWS_STATUS[n.status] || [n.status, 'v-single']
                  return (
                    <li key={n.id}><Link to={'/news-chains?news=' + n.id}><div className="row" style={{ alignItems: 'flex-start' }}><span className="dim num" style={{ width: 40, flexShrink: 0 }}>{fmt.md(n.published_at)}</span><div className="grow"><div>{n.title}</div><div className="entity-meta" style={{ marginTop: 3 }}><span>{n.source}</span><span className={`vbadge ${st[1]}`}>{st[0]}</span><span className="badge badge-muted">{n.sentiment}</span><span className="badge badge-muted">重要度 {n.importance}</span></div></div></div></Link></li>
                  )
                })}
              </ul>
            )}
          </Panel>
          <div className="col" style={{ gap: 12 }}>
            <Panel title="因果链">
              {(data.chains || []).length === 0 ? <div className="note">暂无关联因果链。</div> : (
                <div className="col" style={{ gap: 8 }}>
                  {(data.chains || []).map((c) => {
                    const st = CHAIN_STATUS[c.status] || [c.status, 'v-single']
                    return (
                      <Link key={c.id} to={'/news-chains?chain=' + c.id} className="chain-card">
                        <div className="between"><span className="chain-title" style={{ fontSize: 12.5 }}>{c.title}</span><span className={`vbadge ${st[1]}`}>{st[0]}</span></div>
                        <div className="entity-meta" style={{ marginTop: 5 }}><span className="badge badge-muted">{c.direction}</span><span>置信度 {fmt.num(c.confidence, 0)}</span><span>强度 {fmt.num(c.strength, 0)}</span></div>
                      </Link>
                    )
                  })}
                </div>
              )}
            </Panel>
            <Panel title="相关异动" subtitle="触发事件与处理状态">
              {(data.anomalies || []).length === 0 ? <div className="note">暂无关联异动事件。</div> : (
                <ul className="list-plain">
                  {(data.anomalies || []).map((a) => (
                    <li key={a.id}><div className="row" style={{ alignItems: 'flex-start' }}><span className="badge badge-muted" style={{ flexShrink: 0 }}>{a.event_time || a.triggered_at?.slice(11, 16)}</span><div className="grow"><div><b>{a.type_label || a.title}</b> <span className="dim">{a.direction}</span> <VerifyBadge status={a.status} /></div><div className="note">{a.description}</div></div></div></li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>
        </div>
      )}
    </div>
  )
}
