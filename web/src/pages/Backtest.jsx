import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, GitCompare, History, Play, Pause, RefreshCw, ShieldCheck, SkipBack, SkipForward, XCircle } from 'lucide-react'
import { api, fmt } from '../lib/api'
import { useApp } from '../App'
import { Chart, Panel, Loading, ErrorBox, Tabs, Badge, Pct, VerifyBadge, Field, Toggle, toast, Spinner, Empty, AXIS, TOOLTIP } from '../lib/ui'

const METRIC_DEFS = [
  ['cumulative_return', '累计收益', '%'], ['annualized_return', '年化收益', '%'], ['benchmark_return', '基准收益', '%'], ['excess_return', '超额收益', '%'],
  ['max_drawdown', '最大回撤', '%'], ['sharpe', '夏普比率', ''], ['win_rate', '日胜率', '%'], ['rank_ic_mean', 'RankIC 均值', ''],
  ['rank_ic_ir', 'ICIR', ''], ['precision_at_k', 'TopK 胜率', '%'], ['profit_loss_ratio', '盈亏比', ''], ['trade_count', '交易笔数', ''],
]
const REGIME_CN = { freeze: '冰点', repair: '修复', ferment: '扩散', climax: '高潮', retreat: '退潮' }
const assumptionList = (a) => (Array.isArray(a) ? a : a && typeof a === 'object' ? Object.values(a) : a ? [String(a)] : [])

function equityOption(b) {
  const eq = b.equity || []
  const dates = eq.map((x) => x.date.slice(5))
  const s = eq.map((x) => ((x.strategy - 1) * 100))
  const bm = eq.map((x) => ((x.benchmark - 1) * 100))
  const dd = (b.drawdown || []).map((x) => x.drawdown)
  return {
    animation: false, color: ['#f0b90b', '#3d8bff', '#f5455c'],
    tooltip: { ...TOOLTIP, valueFormatter: (v) => (v === null || v === undefined ? '—' : fmt.num(v, 2) + '%') },
    legend: { top: 0, textStyle: { color: '#c4d1e6', fontSize: 11 }, data: ['策略净值', '基准', '回撤'] },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [{ left: 54, right: 18, top: 30, height: '52%' }, { left: 54, right: 18, top: '72%', height: '18%' }],
    xAxis: [
      { type: 'category', data: dates, gridIndex: 0, ...AXIS, axisLabel: { show: false }, splitLine: { show: false } },
      { type: 'category', data: dates, gridIndex: 1, ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, interval: Math.max(1, Math.floor(dates.length / 6)) } },
    ],
    yAxis: [
      { type: 'value', gridIndex: 0, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v) => `${v}%` } },
      { type: 'value', gridIndex: 1, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v) => `${v}%` }, splitNumber: 2 },
    ],
    series: [
      { name: '策略净值', type: 'line', data: s, showSymbol: false, xAxisIndex: 0, yAxisIndex: 0, lineStyle: { width: 2, color: '#f0b90b' }, itemStyle: { color: '#f0b90b' }, areaStyle: { color: 'rgba(240,185,11,0.08)' } },
      { name: '基准', type: 'line', data: bm, showSymbol: false, xAxisIndex: 0, yAxisIndex: 0, lineStyle: { width: 1.4, color: '#3d8bff' }, itemStyle: { color: '#3d8bff' } },
      { name: '回撤', type: 'line', data: dd, showSymbol: false, xAxisIndex: 1, yAxisIndex: 1, lineStyle: { width: 1.2, color: '#f5455c' }, itemStyle: { color: '#f5455c' }, areaStyle: { color: 'rgba(245,69,92,0.22)' } },
    ],
  }
}
function icOption(b) {
  const ic = b.daily_ic || []
  return {
    animation: false,
    tooltip: { ...TOOLTIP, valueFormatter: (v) => fmt.num(v, 3) },
    grid: { left: 46, right: 14, top: 14, bottom: 24 },
    xAxis: { type: 'category', data: ic.map((x) => x.date.slice(5)), ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, interval: Math.max(1, Math.floor(ic.length / 6)) } },
    yAxis: { type: 'value', ...AXIS },
    series: [{ name: 'RankIC', type: 'bar', data: ic.map((x) => ({ value: x.ic, itemStyle: { color: x.ic >= 0 ? 'rgba(245,69,92,0.75)' : 'rgba(31,192,138,0.75)' } })), barMaxWidth: 8 }],
  }
}
function compareOption(curves) {
  const colors = ['#f0b90b', '#3d8bff', '#f5455c', '#1fc08a']
  const base = curves[0]?.equity || []
  const dates = base.map((x) => x.date.slice(5))
  return {
    animation: false, color: colors,
    tooltip: { ...TOOLTIP, valueFormatter: (v) => (v === null || v === undefined ? '—' : fmt.num(v, 2) + '%') },
    legend: { top: 0, textStyle: { color: '#c4d1e6', fontSize: 11 } },
    grid: { left: 54, right: 18, top: 34, bottom: 26 },
    xAxis: { type: 'category', data: dates, ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, interval: Math.max(1, Math.floor(dates.length / 6)) } },
    yAxis: { type: 'value', ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v) => `${v}%` } },
    series: curves.map((c, i) => ({ name: c.name, type: 'line', data: (c.equity || []).map((x) => (x.strategy - 1) * 100), showSymbol: false, lineStyle: { width: 1.8, color: colors[i % 4] }, itemStyle: { color: colors[i % 4] } })),
  }
}

function SnapshotPlayer({ snapItems, detail, index, onIndex, playing, setPlaying }) {
  const p = detail?.payload || {}
  const snap = detail?.snapshot || {}
  const integrity = detail?.integrity || {}
  return (
    <div className="col" style={{ gap: 12 }}>
      <Panel title="时点回放播放器" subtitle="快照不可变 · 只读回放 · 校验和验证内容未被篡改"
        extra={<>
          <button className="btn btn-sm" disabled={index <= 0} onClick={() => onIndex(index - 1)}><SkipBack size={12} />上一时点</button>
          <button className="btn btn-sm btn-primary" onClick={() => setPlaying(!playing)}>{playing ? <><Pause size={12} />暂停</> : <><Play size={12} />自动播放</>}</button>
          <button className="btn btn-sm" disabled={index >= snapItems.length - 1} onClick={() => onIndex(index + 1)}><SkipForward size={12} />下一时点</button>
        </>}>
        <div className="row wrap" style={{ gap: 6, marginBottom: 10 }}>
          {snapItems.map((s, i) => (
            <button key={s.id} className={`chip ${i === index ? 'active' : ''}`} onClick={() => onIndex(i)} title={s.label}>
              {s.trade_date.slice(5)} {s.phase || fmt.hm(s.as_of)}
            </button>
          ))}
        </div>
        {!detail ? <Loading /> : (
          <div className="col" style={{ gap: 10 }}>
            <div className="between wrap">
              <div>
                <div className="bold" style={{ fontSize: 14 }}>{snap.trade_date} · {snap.phase || fmt.hm(snap.as_of)} · {snap.label}</div>
                <div className="note">交易日 {snap.trade_date} · 时段 {snap.session} · 生成于 {fmt.time(snap.created_at)} · {snap.is_final ? '最终快照' : '盘中/盘前时点快照'}</div>
              </div>
              <div className="row" style={{ gap: 6 }}>
                <Badge tone={p.regime?.code === 'retreat' || p.regime?.code === 'freeze' ? 'green' : 'red'}>{p.regime?.label || '—'} · {fmt.num(p.regime?.score, 0)} 分</Badge>
                {integrity.valid ? <Badge tone="green"><ShieldCheck size={11} />校验和一致</Badge> : <Badge tone="red">校验和不一致</Badge>}
              </div>
            </div>
            <div className="callout small">
              <b>回放说明：</b>D1（2026-12-22 扩散日）与 D2（2026-12-18 退潮日）为两个独立情景日；同一交易日内 09:05 → 10:30 → 14:00 → 15:05 → 19:30 展示当时可见信息与后续演进（收盘最终、龙虎榜修订）。快照存储 checksum {snap.checksum}，重算 {integrity.recomputed}。
            </div>
            <div className="grid g4" style={{ gap: 8 }}>
              {[['上涨/下跌', `${p.stats?.up ?? '—'} / ${p.stats?.down ?? '—'}`], ['涨停/跌停', `${p.stats?.limit_up ?? '—'} / ${p.stats?.limit_down ?? '—'}`], ['炸板率', `${fmt.num(p.stats?.broken_rate, 1)}%`], ['最高板', `${p.stats?.max_board ?? '—'} 板`]].map(([l, v]) => (
                <div key={l} className="stat" style={{ padding: '8px 10px' }}><div className="stat-label">{l}</div><div className="stat-value" style={{ fontSize: 17 }}>{v}</div></div>
              ))}
            </div>
            <div className="grid g2" style={{ gap: 10 }}>
              <div>
                <div className="bold mb8">当时指数快照</div>
                <table className="tbl compact"><thead><tr><th>指数</th><th className="r">点位</th><th className="r">涨跌幅</th></tr></thead>
                  <tbody>{(p.indices || []).map((x) => <tr key={x.code}><td>{x.name}</td><td className="r num">{fmt.num(x.price)}</td><td className="r"><Pct value={x.pct_chg} /></td></tr>)}</tbody></table>
              </div>
              <div>
                <div className="bold mb8">当时强势板块</div>
                {(p.top_sectors || []).map((s) => <div key={s.code} className="row between" style={{ padding: '4px 0', borderBottom: '1px dashed rgba(42,58,85,0.45)' }}><span>{s.name}</span><span className="row" style={{ gap: 8 }}><span className="xsmall muted">涨停 {s.limit_up_count}</span><Pct value={s.pct_chg} /></span></div>)}
                <div className="note mt8">龙虎榜：{p.lhb?.status || '—'}（{p.lhb?.count ?? 0} 条）· 异动 {p.anomaly_count ?? 0} 条 · 资讯 {p.news_count ?? 0} 条</div>
              </div>
            </div>
            {(p.top_signals || []).length > 0 && (
              <div>
                <div className="bold mb8">当时热门个股（快照时点可见）</div>
                <div className="tbl-wrap"><table className="tbl compact">
                  <thead><tr><th>#</th><th>名称</th><th>层级</th><th className="r">评分</th><th className="r">置信度</th><th className="r">涨跌幅</th></tr></thead>
                  <tbody>{(p.top_signals || []).map((s) => <tr key={s.code}><td className="num">{s.rank}</td><td><div className="name-cell"><span>{s.name}</span><small>{s.code}</small></div></td><td><span className={`vbadge ${ { core: 'tier-core', watch: 'tier-watch', candidate: 'tier-candidate', risk_excluded: 'tier-risk', insufficient_data: 'tier-nodata' }[s.tier] || '' }`}>{ { core: '核心', watch: '观察', candidate: '候选', risk_excluded: '风险剔除', insufficient_data: '数据不足' }[s.tier] || s.tier }</span></td><td className="r num">{fmt.num(s.score, 1)}</td><td className="r num">{fmt.num(s.confidence, 1)}%</td><td className="r"><Pct value={s.pct_chg} /></td></tr>)}</tbody>
                </table></div>
              </div>
            )}
            <div className="note">清单文件：{Object.entries(detail.manifest?.source_counts || {}).map(([k, v]) => `${k} ${v}`).join(' · ')} · 校验算法 {detail.manifest?.checksum_algorithm || 'SHA-256(payload)[:16]'}</div>
          </div>
        )}
      </Panel>
    </div>
  )
}

export default function Backtest() {
  const { meta } = useApp()
  const [tab, setTab] = useState('backtest')
  const [metaData, setMetaData] = useState(null)
  const [list, setList] = useState([])
  const [detail, setDetail] = useState(null)
  const [dLoading, setDLoading] = useState(false)
  const [form, setForm] = useState({ name: '', strategy_version: '', start_date: '', end_date: '', top_k: 5, cost_bps: 30, regime_filter: true, limit_up_block: true })
  const [running, setRunning] = useState(false)
  const [runErr, setRunErr] = useState('')
  const [compareIds, setCompareIds] = useState([])
  const [compare, setCompare] = useState(null)
  const [snaps, setSnaps] = useState(null)
  const [snapIdx, setSnapIdx] = useState(0)
  const [snapDetail, setSnapDetail] = useState(null)
  const [playing, setPlaying] = useState(false)
  const playRef = useRef(null)

  const loadMeta = async () => {
    try {
      const m = await api('/research/meta')
      setMetaData(m)
      setForm((f) => ({ ...f, strategy_version: f.strategy_version || m.active_version, start_date: f.start_date || m.default_start, end_date: f.end_date || m.default_end }))
    } catch (e) { setRunErr(e.message) }
  }
  const loadList = async (selectId) => {
    try {
      const d = await api('/research/backtests')
      setList(d.items || [])
      const id = selectId || d.items?.[0]?.id
      if (id && (!detail || selectId)) loadDetail(id)
    } catch (e) { /* ignore */ }
  }
  const loadDetail = async (id) => {
    setDLoading(true)
    try { const d = await api('/research/backtests/' + id); setDetail(d.backtest) } catch (e) { toast(e.message, 'error') } finally { setDLoading(false) }
  }
  useEffect(() => { loadMeta(); loadList() }, [meta?.data_mode])
  useEffect(() => { if (tab === 'snapshots' && !snaps) api('/research/snapshots').then((d) => { setSnaps(d); setSnapIdx(Math.max(0, (d.items || []).length - 1)) }).catch((e) => toast(e.message, 'error')) }, [tab])
  useEffect(() => {
    const item = snaps?.items?.[snapIdx]
    if (!item) { setSnapDetail(null); return }
    let stop = false
    api('/research/snapshots/' + item.id).then((d) => { if (!stop) setSnapDetail(d) }).catch(() => { if (!stop) setSnapDetail(null) })
    return () => { stop = true }
  }, [snaps, snapIdx])
  useEffect(() => {
    if (!playing) { clearInterval(playRef.current); return }
    playRef.current = setInterval(() => {
      setSnapIdx((i) => { if (!snaps?.items || i >= snaps.items.length - 1) { setPlaying(false); return i } return i + 1 })
    }, 2600)
    return () => clearInterval(playRef.current)
  }, [playing, snaps])

  const live = meta?.data_mode === 'live' || metaData?.available === false
  const run = async () => {
    setRunning(true); setRunErr('')
    try {
      const res = await api('/research/backtests', { method: 'POST', body: { ...form, top_k: Number(form.top_k), cost_bps: Number(form.cost_bps) } })
      toast(`回测完成：${res.backtest.name}`, 'ok')
      setDetail(res.backtest)
      setTab('backtest')
      await loadList(res.backtest.id)
    } catch (e) { setRunErr(e.message) } finally { setRunning(false) }
  }
  const toggleCmp = (id) => setCompareIds((ids) => ids.includes(id) ? ids.filter((x) => x !== id) : (ids.length >= 4 ? ids : [...ids, id]))
  const doCompare = async () => {
    if (compareIds.length < 1) { toast('请先勾选至少一个回测记录', 'error'); return }
    try { setCompare(await api('/research/compare?ids=' + compareIds.join(','))) } catch (e) { toast(e.message, 'error') }
  }
  const eqOpt = useMemo(() => (detail && detail.equity?.length ? equityOption(detail) : null), [detail])
  const icOpt = useMemo(() => (detail && detail.daily_ic?.length ? icOption(detail) : null), [detail])
  const cmpOpt = useMemo(() => (compare?.curves?.length ? compareOption(compare.curves) : null), [compare])
  const precheckDays = useMemo(() => {
    if (!metaData?.dates || !form.start_date || !form.end_date) return null
    return metaData.dates.filter((d) => d >= form.start_date && d <= form.end_date).length
  }, [metaData, form.start_date, form.end_date])

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">回溯与回测 <span className="badge badge-blue">Point-in-Time · 无未来函数</span></div>
          <div className="page-sub">时点快照只读回放 + 走步回测：T+1 开盘买入、T+2 开盘卖出、费用 30bp（可配）；冰点/退潮空仓、高潮 TopK−1；同一原始快照 + 同一参数版本 → 结果哈希一致。{live && ' 真实模式暂无历史样本，仅演示模式可用。'}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={() => { loadMeta(); loadList() }}><RefreshCw size={12} />刷新</button></div>
      </div>

      <Tabs tabs={[{ key: 'backtest', label: '策略回测' }, { key: 'snapshots', label: '快照与回放', count: snaps?.items?.length }]} value={tab} onChange={setTab} />

      {live && <div className="callout warn">{metaData?.note || '真实模式暂无历史日线样本，回测仅在演示模式可用；请切回演示模式。'}</div>}

      {tab === 'backtest' && (
        <>
          <div className="grid g-1-2">
            <Panel title="新建回测" subtitle={`样本区间 ${metaData?.min_date || '—'} ~ ${metaData?.max_date || '—'} · ${metaData?.trading_days ?? '—'} 个交易日`}>
              <div className="col" style={{ gap: 10 }}>
                <div className="form-grid">
                  <div className="full"><Field label="回测名称"><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="留空则自动命名" /></Field></div>
                  <Field label="策略版本"><select value={form.strategy_version} onChange={(e) => setForm({ ...form, strategy_version: e.target.value })}>{(metaData?.versions || []).map((v) => <option key={v.version} value={v.version}>{v.version} · {v.state_label}</option>)}</select></Field>
                  <Field label="Top K"><input type="number" min={1} max={20} value={form.top_k} onChange={(e) => setForm({ ...form, top_k: e.target.value })} /></Field>
                  <Field label="开始日期"><input type="date" value={form.start_date} min={metaData?.min_date} max={metaData?.max_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></Field>
                  <Field label="结束日期"><input type="date" value={form.end_date} min={metaData?.min_date} max={metaData?.max_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></Field>
                  <Field label="单边费用（bp）" hint="双边合计 2×"><input type="number" min={0} max={200} value={form.cost_bps} onChange={(e) => setForm({ ...form, cost_bps: e.target.value })} /></Field>
                  <Field label="基准"><select disabled value={metaData?.benchmarks?.[0] || ''}>{(metaData?.benchmarks || []).map((b) => <option key={b}>{b}</option>)}</select></Field>
                  <div className="full row wrap" style={{ gap: 16 }}>
                    <Toggle checked={form.regime_filter} onChange={(v) => setForm({ ...form, regime_filter: v })} label="情绪过滤（冰点/退潮空仓）" />
                    <Toggle checked={form.limit_up_block} onChange={(v) => setForm({ ...form, limit_up_block: v })} label="涨停无法买入跳过" />
                  </div>
                </div>
                <div className="callout small">
                  <div className="row between"><b>运行前预检</b>{precheckDays !== null && (precheckDays >= 30 ? <Badge tone="green"><CheckCircle2 size={11} />样本充足</Badge> : <Badge tone="amber">样本偏少</Badge>)}</div>
                  <div className="mt8">区间交易日：<b>{precheckDays ?? '—'}</b> 天{precheckDays !== null && precheckDays < 90 ? `（建议 ≥ 90 天，当前 ${precheckDays} 天，指标波动会偏大）` : ''}；版本 <b>{form.strategy_version || '—'}</b>；T+1 开盘买 / T+2 开盘卖；调仓日按当日收盘评分。同一配置重复运行结果一致（确定性）。</div>
                </div>
                {runErr && <div className="callout danger">{runErr}</div>}
                <button className="btn btn-primary" disabled={running || live} onClick={run}>{running ? <><Spinner />回测运行中…</> : <><Play size={13} />运行回测</>}</button>
                <div className="note">回测仅用于研究验证策略参数，不代表未来收益；演示模式历史序列含可学习信号，仅用于展示回测、进化与门禁流程。</div>
              </div>
            </Panel>

            <Panel pad={false} title={`历史回测（${list.length}）`} subtitle="勾选 1–4 个记录进行对比"
              extra={<button className="btn btn-sm btn-blue" disabled={compareIds.length < 1} onClick={doCompare}><GitCompare size={12} />对比所选（{compareIds.length}）</button>}>
              <div className="tbl-wrap" style={{ maxHeight: 520 }}>
                <table className="tbl">
                  <thead><tr><th style={{ width: 28 }}></th><th>回测</th><th>版本</th><th>区间</th><th className="r">累计收益</th><th className="r">超额</th><th className="r">最大回撤</th><th className="r">RankIC</th><th className="r">TopK</th><th>状态</th></tr></thead>
                  <tbody>
                    {list.map((b) => (
                      <tr key={b.id} className={`clickable ${detail?.id === b.id ? 'selected' : ''}`} onClick={() => loadDetail(b.id)}>
                        <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={compareIds.includes(b.id)} onChange={() => toggleCmp(b.id)} style={{ width: 'auto' }} /></td>
                        <td><div className="name-cell"><span className="bold">{b.name}</span><small>{b.id} · {fmt.time(b.created_at)} · {b.created_by}</small></div></td>
                        <td><span className="badge badge-gold">{b.strategy_version}</span></td>
                        <td className="small mono">{b.start_date?.slice(5)} ~ {b.end_date?.slice(5)}</td>
                        <td className={`r num bold ${fmt.pctClass(b.metrics?.cumulative_return)}`}>{fmt.pct(b.metrics?.cumulative_return)}</td>
                        <td className={`r num ${fmt.pctClass(b.metrics?.excess_return)}`}>{fmt.pct(b.metrics?.excess_return)}</td>
                        <td className="r num">{fmt.pct(b.metrics?.max_drawdown)}</td>
                        <td className="r num">{fmt.num(b.metrics?.rank_ic_mean, 3)}</td>
                        <td className="r num">{b.config?.top_k ?? '—'}</td>
                        <td><span className={`vbadge ${b.status === 'completed' ? 'v-ok' : b.status === 'failed' ? 'v-conflict' : 'v-prov'}`}>{b.status === 'completed' ? '完成' : b.status === 'failed' ? '失败' : b.status}</span></td>
                      </tr>
                    ))}
                    {list.length === 0 && <tr><td colSpan={10} className="tbl-empty">暂无回测记录</td></tr>}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>

          {compare && (
            <Panel title="版本对比" subtitle="对比仅在口径一致（区间、基准、费用、TopK）时才有意义" extra={<button className="btn btn-xs btn-ghost" onClick={() => { setCompare(null); setCompareIds([]) }}>关闭对比</button>}>
              <div className="grid g-1-2" style={{ gap: 12 }}>
                <div className="tbl-wrap">
                  <table className="tbl compact">
                    <thead><tr><th>指标</th>{compare.items.map((it) => <th key={it.id} className="r">{it.strategy_version}<div className="xsmall dim">{it.config?.top_k ? `Top${it.config.top_k}` : ''}</div></th>)}</tr></thead>
                    <tbody>
                      {compare.metric_rows.map((row) => (
                        <tr key={row.key}><td>{row.label}</td>{row.values.map((v) => <td key={v.id} className={`r num ${row.best_id === v.id ? 'okc bold' : ''}`}>{typeof v.value === 'number' ? fmt.num(v.value, row.key.includes('count') ? 0 : 2) : '—'}{row.best_id === v.id ? ' ★' : ''}</td>)}</tr>
                      ))}
                      <tr><td>区间 / 配置</td>{compare.items.map((it) => <td key={it.id} className="r xsmall muted">{it.start_date?.slice(5)}~{it.end_date?.slice(5)}<br />费用 {it.config?.cost_bps}bp</td>)}</tr>
                    </tbody>
                  </table>
                </div>
                <div>{cmpOpt ? <Chart option={cmpOpt} height={300} /> : <Empty text="暂无可对比净值" />}<div className="note mt8">{compare.note}</div></div>
              </div>
            </Panel>
          )}

          {detail && (
            <>
              <Panel title={`回测结果 · ${detail.name}`} subtitle={`${detail.start_date} ~ ${detail.end_date} · ${detail.strategy_version} · Top${detail.config?.top_k} · 费用 ${detail.config?.cost_bps}bp · ${detail.created_at ? fmt.time(detail.created_at) : ''}`}
                extra={<div className="row" style={{ gap: 6 }}><Badge tone={detail.status === 'completed' ? 'green' : 'red'}>{detail.status === 'completed' ? '已完成' : detail.status}</Badge><Badge tone="muted">覆盖 {fmt.num(detail.data_coverage, 1)}%</Badge></div>}>
                {dLoading && !detail ? <Loading /> : (
                  <div className="col" style={{ gap: 12 }}>
                    <div className="stat-row" style={{ gridTemplateColumns: 'repeat(6, minmax(0,1fr))' }}>
                      {METRIC_DEFS.map(([k, label, unit]) => {
                        const v = detail.metrics?.[k]
                        const cls = ['cumulative_return', 'annualized_return', 'excess_return', 'rank_ic_mean', 'sharpe', 'profit_loss_ratio'].includes(k) ? fmt.pctClass(v) : (k === 'max_drawdown' ? 'dangerc' : '')
                        return <div key={k} className="stat" style={{ padding: '8px 10px' }}><div className="stat-label">{label}</div><div className={`stat-value ${cls}`} style={{ fontSize: 18 }}>{typeof v === 'number' ? (k === 'trade_count' ? fmt.int(v) : fmt.num(v, ['win_rate', 'precision_at_k'].includes(k) ? 1 : 2) + unit) : '—'}</div></div>
                      })}
                    </div>
                    <div className="grid g-3-2" style={{ gap: 12 }}>
                      <div>{eqOpt ? <Chart option={eqOpt} height={310} /> : <Empty text="暂无净值数据" />}<div className="note">上：策略净值 vs 基准（累计收益 %）；下：回撤（%）。基准为等权合成指数。</div></div>
                      <div>{icOpt ? <Chart option={icOpt} height={310} /> : <Empty text="暂无 IC 数据" />}<div className="note">每日截面 RankIC：评分与未来 1 日收益的秩相关；ICIR = 均值 / 标准差。</div></div>
                    </div>
                    <div className="grid g2" style={{ gap: 12 }}>
                      <div>
                        <div className="bold mb8">评分分桶（验证单调性）</div>
                        <table className="tbl compact">
                          <thead><tr><th>评分桶</th><th className="r">样本数</th><th className="r">平均次日收益%</th><th className="r">胜率%</th><th className="r">平均评分</th><th className="r">桶内 IC</th></tr></thead>
                          <tbody>{(detail.buckets || []).map((b) => <tr key={b.bucket}><td><b>{b.bucket}</b></td><td className="r num">{b.count}</td><td className={`r num ${fmt.pctClass(b.avg_return)}`}>{fmt.sign(b.avg_return, 2)}</td><td className="r num">{fmt.num(b.win_rate, 1)}</td><td className="r num">{fmt.num(b.avg_score, 1)}</td><td className="r num">{fmt.num(b.ic, 3)}</td></tr>)}</tbody>
                        </table>
                      </div>
                      <div>
                        <div className="bold mb8">分组统计</div>
                        <div className="code" style={{ maxHeight: 150 }}>{JSON.stringify(detail.groups || {}, null, 2)}</div>
                        <div className="note mt8">{assumptionList(detail.assumptions).slice(0, 3).join('；')}</div>
                      </div>
                    </div>
                    <div>
                      <div className="bold mb8">交易明细（{detail.metrics?.trade_count ?? (detail.trades || []).length} 笔）</div>
                      <div className="tbl-wrap" style={{ maxHeight: 340 }}>
                        <table className="tbl compact">
                          <thead><tr><th>买入日</th><th>代码</th><th>名称</th><th>板块</th><th className="r">评分</th><th className="r">置信度</th><th className="r">买入价</th><th>卖出日</th><th className="r">收益%</th><th>阶段</th><th className="r">标签</th></tr></thead>
                          <tbody>{(detail.trades || []).map((t, i) => (
                            <tr key={i}><td className="mono small">{t.date}</td><td className="mono small">{t.code}</td><td>{t.name}</td><td className="mono xsmall">{t.sector}</td><td className="r num">{fmt.num(t.score, 1)}</td><td className="r num">{fmt.num(t.confidence, 1)}</td><td className="r num">{fmt.num(t.entry_price)}</td><td className="mono small">{t.exit_date}</td><td className={`r num bold ${fmt.pctClass(t.return_pct)}`}>{fmt.pct(t.return_pct)}</td><td className="small">{REGIME_CN[t.regime] || t.regime}</td><td className="r">{t.label ? <Badge tone="red">命中</Badge> : <Badge tone="muted">未命中</Badge>}</td></tr>
                          ))}</tbody>
                        </table>
                      </div>
                    </div>
                    <div className="note">口径说明：{assumptionList(detail.assumptions).length ? assumptionList(detail.assumptions).join('；') : 'T+1 开盘买入、T+2 开盘卖出、费用按双边计、涨停开盘不可买入则跳过。'} 回测结果与参数版本绑定，可复现。</div>
                  </div>
                )}
              </Panel>
            </>
          )}
        </>
      )}

      {tab === 'snapshots' && (
        snaps === null ? <Loading /> : snaps.items?.length === 0 ? <Panel title="快照回放"><div className="callout warn">{snaps.note || '暂无快照'}</div></Panel> : (
          <SnapshotPlayer snapItems={snaps.items} detail={snapDetail} index={snapIdx} onIndex={(i) => { setPlaying(false); setSnapIdx(i) }} playing={playing} setPlaying={setPlaying} />
        )
      )}
    </div>
  )
}
