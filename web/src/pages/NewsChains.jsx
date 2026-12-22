import React, { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowRight, CheckCircle2, GitBranch, RefreshCw, RotateCcw, Sparkles, XCircle } from 'lucide-react'
import { api, fmt, useApi, NEWS_STATUS, CHAIN_STATUS } from '../lib/api'
import { useApp } from '../App'
import { useRealtime } from '../lib/rt'
import { Chart, Panel, Loading, ErrorBox, Badge, Modal, Field, toast, Spinner, Empty, VerifyBadge } from '../lib/ui'

const NODE_TYPE_LABEL = { event: '事件', variable: '变量', sector: '板块', stock: '个股', factor: '因子', macro: '宏观', policy: '政策' }
const NODE_COLOR = { event: '#3d8bff', variable: '#9d7bff', sector: '#f0b90b', stock: '#f5455c', factor: '#28c8d8' }

function graphOption(chain) {
  const nodes = chain.nodes || []
  const edges = chain.edges || []
  const types = [...new Set(nodes.map((n) => n.type || 'event'))]
  const cols = {}
  types.forEach((t, i) => { cols[t] = i })
  const rowCount = {}
  const pos = {}
  const data = nodes.map((n) => {
    const t = n.type || 'event'
    const r = rowCount[t] || 0
    rowCount[t] = r + 1
    const x = types.length > 1 ? 70 + cols[t] * (620 / (types.length - 1)) : 360
    const y = 48 + r * 66
    pos[n.id] = [x, y]
    return { name: n.id, label: { show: true, formatter: n.label.length > 10 ? n.label.slice(0, 10) + '…' : n.label, color: '#e7eef8', fontSize: 11, position: 'bottom' },
      x, y, symbolSize: 34, itemStyle: { color: NODE_COLOR[t] || '#8b9bb4', borderColor: 'rgba(255,255,255,0.25)' },
      tooltip: { formatter: `${NODE_TYPE_LABEL[t] || t}：${n.label}${n.entity_id ? `<br/>关联：${n.entity_id}` : ''}` } }
  })
  const maxRows = Math.max(1, ...Object.values(rowCount))
  return {
    animation: false,
    tooltip: { trigger: 'item', backgroundColor: 'rgba(13,19,31,0.96)', borderColor: '#2a364d', textStyle: { color: '#e6edf7', fontSize: 12 } },
    series: [{
      type: 'graph', layout: 'none', roam: false, data,
      links: edges.map((e) => ({ source: e.source, target: e.target, label: { show: true, formatter: e.relation || '', color: '#9fb3d1', fontSize: 10 }, lineStyle: { color: e.direction === '利空' ? '#1fc08a' : '#5b7cae', width: Math.max(1, (e.strength || 50) / 35), curveness: 0.12, opacity: 0.85 }, tooltip: { formatter: '' } })),
      edgeSymbol: ['none', 'arrow'], edgeSymbolSize: 7,
      left: 50, right: 70, top: 30, bottom: 60,
      silent: false, focusNodeAdjacency: false,
    }],
    __height: Math.max(220, Math.min(360, 100 + maxRows * 66)),
  }
}

export default function NewsChains() {
  const { meta } = useApp()
  const [sp, setSp] = useSearchParams()
  const [f, setF] = useState({ status: '', category: '', q: '', date: '' })
  const [list, setList] = useState(null)
  const [listLoading, setListLoading] = useState(true)
  const [listErr, setListErr] = useState('')
  const [selNews, setSelNews] = useState(sp.get('news') || '')
  const [newsDetail, setNewsDetail] = useState(null)
  const [chainsData, setChainsData] = useState(null)
  const [selChain, setSelChain] = useState(sp.get('chain') || '')
  const [chainFilter, setChainFilter] = useState('')
  const [review, setReview] = useState(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [extractOpen, setExtractOpen] = useState(false)
  const [extractIds, setExtractIds] = useState([])
  const [extractRes, setExtractRes] = useState(null)
  const [extracting, setExtracting] = useState(false)

  const loadNews = async () => {
    setListLoading(true); setListErr('')
    const qs = new URLSearchParams()
    Object.entries(f).forEach(([k, v]) => { if (v) qs.set(k, v) })
    try { setList(await api('/news?' + qs.toString())) } catch (e) { setListErr(e.message) } finally { setListLoading(false) }
  }
  const loadChains = async () => {
    try { setChainsData(await api('/chains')) } catch (e) { toast(e.message, 'error') }
  }
  useEffect(() => { const t = setTimeout(loadNews, 150); return () => clearTimeout(t) }, [f.status, f.category, f.q, f.date])
  useEffect(() => { loadChains() }, [])
  useEffect(() => {
    if (!selNews) { setNewsDetail(null); return }
    let stop = false
    api('/news/' + encodeURIComponent(selNews)).then((d) => { if (!stop) setNewsDetail(d) }).catch(() => { if (!stop) setNewsDetail(null) })
    return () => { stop = true }
  }, [selNews])
  useEffect(() => {
    if (selNews || !list?.items?.length) return
    setSelNews(list.items[0].id)
  }, [list])
  useEffect(() => {
    if (!selChain && chainsData?.items?.length) setSelChain(chainsData.items[0].id)
  }, [chainsData])

  useRealtime((env) => {
    if (meta?.data_mode === 'live') return
    if (['news.ingested', 'chain.created', 'chain.updated'].includes(env.type)) {
      loadNews(); loadChains()
    }
  })

  const items = list?.items || []
  const chains = (chainsData?.items || []).filter((c) => !chainFilter || c.status === chainFilter)
  const chain = chains.find((c) => c.id === selChain) || (chainsData?.items || []).find((c) => c.id === selChain)
  const cOpt = useMemo(() => (chain ? graphOption(chain) : null), [chain])
  const nd = newsDetail?.news
  const live = meta?.data_mode === 'live'

  const openReview = (action) => { setReview(action); setReason('') }
  const submitReview = async () => {
    if (!chain) return
    setBusy(true)
    try {
      const res = await api(`/chains/${chain.id}/review`, { method: 'POST', body: { action: review, reason } })
      toast(`因果链 ${chain.id} 已${{ confirm: '确认', reject: '否决', reopen: '重新打开' }[review]}`, 'ok')
      setReview(null); setReason('')
      await loadChains()
      setChainsData((d) => d ? { ...d, items: d.items.map((c) => c.id === res.chain.id ? res.chain : c) } : d)
    } catch (e) { toast(e.message, 'error') } finally { setBusy(false) }
  }
  const runExtract = async () => {
    if (!extractIds.length) { toast('请至少选择一条已核验或官方单源资讯', 'error'); return }
    setExtracting(true); setExtractRes(null)
    try {
      const res = await api('/chains/ai-extract', { method: 'POST', body: { news_ids: extractIds } })
      setExtractRes(res)
      await loadChains()
      setSelChain(res.chain.id)
      toast(`AI 抽取完成（${res.ai?.label || res.ai?.status}），生成 ${res.chain.id}`, 'ok')
    } catch (e) { toast(e.message, 'error') } finally { setExtracting(false) }
  }

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">财经资讯与因果链 <span className="badge badge-blue">转载只计一个来源 · 独立来源 ≥2 才可 confirmed</span></div>
          <div className="page-sub">{list?.note || '事实冲突 / 撤回 / 待确认资讯不得作为强证据；仅系统确认或人工确认的因果链计入策略 C 维度催化加分。'}</div>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={() => { loadNews(); loadChains() }}><RefreshCw size={12} />刷新</button>
          <button className="btn btn-sm btn-blue" disabled={live} onClick={() => { setExtractOpen(true); setExtractRes(null); setExtractIds([]) }}><Sparkles size={12} />AI 抽取因果链</button>
        </div>
      </div>

      {live && <div className="callout warn">真实模式资讯待配置：Tushare MCP news 工具返回权限不足（40203），暂不展示真实资讯与因果链；演示模式提供完整转载去重、冲突标注与 7 条因果链示例。</div>}

      {!live && (
        <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 0.92fr) minmax(0, 1.08fr)', gap: 12 }}>
          {/* 左：资讯列表 + 详情 */}
          <div className="col" style={{ gap: 12 }}>
            <Panel title="财经资讯" subtitle={`${list?.stats?.filtered ?? items.length} / ${list?.stats?.total ?? '—'} 条`} pad={false}>
              <div className="panel-body" style={{ paddingBottom: 8 }}>
                <div className="row wrap" style={{ gap: 6 }}>
                  <input className="search-inline" placeholder="搜索标题 / 摘要 / 实体" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
                  <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })} style={{ width: 130 }}>
                    <option value="">全部状态</option>
                    {Object.entries(NEWS_STATUS).map(([k, [label]]) => <option key={k} value={k}>{label}（{list?.stats?.by_status?.[k] || 0}）</option>)}
                  </select>
                  <select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} style={{ width: 110 }}>
                    <option value="">全部分类</option>
                    {Object.keys(list?.stats?.by_category || {}).map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                  <select value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} style={{ width: 120 }}>
                    <option value="">全部日期</option>
                    <option value="2026-12-22">2026-12-22</option><option value="2026-12-18">2026-12-18</option>
                  </select>
                </div>
                <div className="note mt8">独立来源 {list?.stats?.independent_cluster_count ?? 0} 簇 · 合并转载 {list?.stats?.reprints_merged ?? 0} 次 · AI 分类 {list?.stats?.ai_classified ?? 0} 条</div>
              </div>
              <div className="scroll-y" style={{ maxHeight: 360 }}>
                {listLoading && !list ? <Loading /> : listErr && !list ? <div style={{ padding: 12 }}><ErrorBox error={listErr} onRetry={loadNews} /></div> : (
                  items.length === 0 ? <Empty text="没有符合条件的资讯" /> : items.map((n) => {
                    const st = NEWS_STATUS[n.status] || [n.status, 'v-single']
                    return (
                      <div key={n.id} className={`entity-item ${selNews === n.id ? 'active' : ''}`} onClick={() => setSelNews(n.id)}>
                        <div className="entity-title">{n.importance >= 4 && <span className="badge badge-gold" style={{ marginRight: 4 }}>重要</span>}{n.title}</div>
                        <div className="entity-meta">
                          <span className="num">{fmt.md(n.published_at)} {fmt.hm(n.published_at)}</span><span>{n.source}</span>
                          <span className={`vbadge ${st[1]}`}>{st[0]}</span>
                          {n.independent_sources >= 2 && <span className="badge badge-blue">独立来源 {n.independent_sources}</span>}
                          {n.reprint_count > 0 && <span className="badge badge-muted">转载 {n.reprint_count}</span>}
                          <span className="badge badge-muted">{n.category}</span>
                        </div>
                      </div>
                    )
                  })
                )}
              </div>
            </Panel>

            <Panel title="资讯详情" subtitle={selNews ? `ID ${selNews}` : ''}>
              {!nd ? <div className="note">{selNews ? '加载中…' : '请选择一条资讯查看详情。'}</div> : (
                <div className="col" style={{ gap: 10 }}>
                  <div className="news-title">{nd.title}</div>
                  <div className="entity-meta">
                    <span>{fmt.time(nd.published_at)}</span><span>{nd.source}</span>
                    <span className={`vbadge ${(NEWS_STATUS[nd.status] || [0, 'v-single'])[1]}`}>{(NEWS_STATUS[nd.status] || [nd.status])[0]}</span>
                    <span className="badge badge-muted">{nd.category}</span><span className="badge badge-muted">{nd.sentiment}</span><span className="badge badge-gold">重要度 {nd.importance}</span>
                  </div>
                  {nd.status === 'fact_conflict' && <div className="callout danger"><b>事实冲突：</b>{(nd.conflicts || []).map((c, i) => <div key={i}>{typeof c === 'string' ? c : (c.detail || c.text || JSON.stringify(c))}</div>)}{(!nd.conflicts || nd.conflicts.length === 0) && '该资讯存在未解决的事实冲突，不能作为证据。'}</div>}
                  {nd.status === 'retracted' && <div className="callout warn">该资讯已撤回，仅保留留痕，不作为任何证据使用。</div>}
                  {nd.status === 'pending' && <div className="callout warn">仅有单一来源或尚待第二独立来源确认（pending），不能作为强证据。</div>}
                  {nd.status === 'official_single' && <div className="callout info">官方单源：来自官方公告/权威部门，可用但仅计较弱证据权重。</div>}
                  <div className="small" style={{ lineHeight: 1.8, color: '#d3deee' }}>{nd.content || nd.summary}</div>
                  {nd.ai_summary && <div className="callout small"><b>AI 摘要：</b>{nd.ai_summary} <span className="dim">（{nd.ai_model || 'mock'} · {nd.prompt_version || 'v1.0'}）</span></div>}
                  {(nd.sources || []).length > 0 && <div><div className="xsmall muted mb8">来源与转载簇（转载只计一个来源）</div><div className="pill-row">{(nd.sources || []).map((s, i) => <span key={i} className="chip static">{s}</span>)}<span className="badge badge-blue">独立来源 {nd.independent_sources}</span></div></div>}
                  {(nd.facts || []).length > 0 && <div><div className="xsmall muted mb8">事实要点</div><ul className="list-plain">{(nd.facts || []).map((x, i) => <li key={i} className="small">• {typeof x === 'string' ? x : (x.text || JSON.stringify(x))}</li>)}</ul></div>}
                  {(nd.entities || []).length > 0 && <div><div className="xsmall muted mb8">关联实体</div><div className="pill-row">{(nd.entities || []).map((e, i) => {
                    if (e.type === 'stock' && e.id) return <Link key={i} to={'/stocks/' + String(e.id).split('.')[0]} className="chip">{e.name} ↗</Link>
                    if (e.type === 'sector' && e.id) return <Link key={i} to={'/boards/' + e.id} className="chip">{e.name} ↗</Link>
                    return <span key={i} className="chip static">{e.name}</span>
                  })}</div></div>}
                  {(newsDetail?.chains || []).length > 0 && (
                    <div><div className="xsmall muted mb8">关联因果链</div><div className="pill-row">{newsDetail.chains.map((c) => <button key={c.id} className={`chip ${selChain === c.id ? 'active' : ''}`} onClick={() => setSelChain(c.id)}><GitBranch size={11} />{c.id} · {c.title}</button>)}</div></div>
                  )}
                </div>
              )}
            </Panel>
          </div>

          {/* 右：因果链列表 + 详情 */}
          <div className="col" style={{ gap: 12 }}>
            <Panel title="因果链" subtitle={chainsData?.gate_note || ''} pad={false}
              extra={<select value={chainFilter} onChange={(e) => setChainFilter(e.target.value)} style={{ width: 130 }}><option value="">全部状态</option>{Object.entries(CHAIN_STATUS).map(([k, [l]]) => <option key={k} value={k}>{l}（{chainsData?.stats?.by_status?.[k] || 0}）</option>)}</select>}>
              <div className="panel-body" style={{ padding: 10 }}>
                {chains.length === 0 ? <Empty text="暂无因果链" /> : (
                  <div className="col" style={{ gap: 6 }}>
                    {chains.map((c) => {
                      const st = CHAIN_STATUS[c.status] || [c.status, 'v-single']
                      return (
                        <div key={c.id} className={`chain-card ${selChain === c.id ? 'active' : ''}`} onClick={() => setSelChain(c.id)} style={{ padding: '8px 10px' }}>
                          <div className="between" style={{ alignItems: 'flex-start' }}>
                            <div className="chain-title" style={{ fontSize: 12.5 }}>{c.id} · {c.title}</div>
                            <span className={`vbadge ${st[1]}`} style={{ flexShrink: 0 }}>{c.status_label || st[0]}</span>
                          </div>
                          <div className="entity-meta" style={{ marginTop: 4 }}>
                            <span className="badge badge-muted">{c.direction}</span><span>置信度 {fmt.num(c.confidence, 0)}</span><span>强度 {fmt.num(c.strength, 0)}</span><span>{c.horizon}</span>
                            <span>证据 {c.evidence?.length || 0} 条</span>{c.gated && <span className="badge badge-green">计入 C 维催化</span>}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </Panel>

            {chain && (
              <Panel title={`因果链详情 · ${chain.id}`} subtitle={`${chain.direction} · 置信度 ${fmt.num(chain.confidence, 0)} · 强度 ${fmt.num(chain.strength, 0)} · 有效期至 ${fmt.time(chain.valid_until)}`}
                extra={<span className={`vbadge ${(CHAIN_STATUS[chain.status] || [0, 'v-single'])[1]}`}>{chain.status_label}</span>}>
                <div className="col" style={{ gap: 10 }}>
                  <div className="chain-title" style={{ fontSize: 14 }}>{chain.title}</div>
                  <div className="small" style={{ color: '#c6d3e6', lineHeight: 1.7 }}>{chain.summary}</div>
                  {chain.confirm_block_reason && <div className="callout danger">{chain.confirm_block_reason}</div>}
                  {chain.status === 'expired' && <div className="callout warn">该因果链已过期（有效期 {fmt.time(chain.valid_until)}），不可直接确认，需重新抽取生成新链。</div>}
                  {chain.status === 'rejected' && <div className="callout warn">该因果链已被否决：{chain.review_reason || '—'}（{chain.reviewed_by} · {fmt.time(chain.reviewed_at)}）。</div>}
                  {chain.reviewed_by && chain.status !== 'rejected' && <div className="note">最近复核：{chain.reviewed_by} · {fmt.time(chain.reviewed_at)} · {chain.review_reason || '—'}</div>}
                  {!chain.gated && <div className="callout info">未计入策略 C 维度催化加分：仅「系统确认 / 人工确认」的因果链参与评分（当前状态：{chain.status_label}）。</div>}
                  {chain.gated && <div className="callout ok">已通过证据门槛并计入策略 C 维度催化加分；证据不足或过期后自动失效。</div>}

                  <div>
                    <div className="bold mb8">节点与边关系图</div>
                    <div className="cause-graph">
                      {cOpt ? <Chart option={cOpt} height={cOpt.__height} /> : <Empty text="暂无节点" />}
                    </div>
                    <div className="legend mt8">{Object.entries(NODE_TYPE_LABEL).map(([k, v]) => <span key={k}><i style={{ background: NODE_COLOR[k] || '#8b9bb4' }} />{v}</span>)}</div>
                  </div>

                  {chain.edges?.length > 0 && (
                    <div className="tbl-wrap">
                      <table className="tbl compact">
                        <thead><tr><th>起点</th><th>关系</th><th>终点</th><th>方向</th><th>时滞</th><th className="r">强度</th><th className="r">置信度</th><th>证据</th></tr></thead>
                        <tbody>
                          {chain.edges.map((e, i) => {
                            const label = (id) => (chain.nodes || []).find((n) => n.id === id)?.label || id
                            return (
                              <tr key={i}>
                                <td className="small">{label(e.source)}</td><td><span className="badge badge-muted">{e.relation}</span></td><td className="small">{label(e.target)}</td>
                                <td><span className={e.direction === '利空' ? 'down' : 'up'}>{e.direction}</span></td><td className="small">{e.lag || '—'}</td>
                                <td className="r num">{e.strength ?? '—'}</td><td className="r num">{e.confidence ?? '—'}</td><td className="xsmall mono">{(e.evidence_ids || []).join(', ')}</td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}

                  <div>
                    <div className="bold mb8">证据（{chain.evidence?.length || 0}）</div>
                    {(chain.evidence || []).length === 0 ? <div className="note">暂无证据。</div> : (
                      <ul className="list-plain">
                        {chain.evidence.map((ev, i) => {
                          const st = NEWS_STATUS[ev.status] || [ev.status, 'v-single']
                          return (
                            <li key={i}>
                              <div className="row" style={{ alignItems: 'flex-start' }}>
                                <span className={`vbadge ${st[1]}`} style={{ flexShrink: 0 }}>{st[0]}</span>
                                <div className="grow">
                                  <button className="btn btn-xs btn-ghost" style={{ padding: 0, textAlign: 'left', whiteSpace: 'normal', height: 'auto', display: 'inline' }} onClick={() => setSelNews(ev.news_id)}><b>{ev.news_id}</b> · {ev.title}</button>
                                  <div className="entity-meta" style={{ marginTop: 3 }}><span>{ev.source}</span><span>独立来源 {ev.independent_sources ?? 1}</span><span>{ev.supports}</span></div>
                                </div>
                              </div>
                            </li>
                          )
                        })}
                      </ul>
                    )}
                  </div>

                  <div className="grid g2" style={{ gap: 10 }}>
                    <div>
                      <div className="bold mb8">反证（{chain.counter_evidence?.length || 0}）</div>
                      {(chain.counter_evidence || []).length === 0 ? <div className="note">暂未识别到反证。</div> : <ul className="list-plain">{chain.counter_evidence.map((c, i) => <li key={i} className="small"><span className="warnc">[{c.impact || '反证'}]</span> {c.text}{c.news_id ? <button className="btn btn-xs btn-ghost" onClick={() => setSelNews(c.news_id)}>（{c.news_id}）</button> : null}</li>)}</ul>}
                      <div className="bold mb8 mt12">缺失证据（{chain.missing_evidence?.length || 0}）</div>
                      {(chain.missing_evidence || []).length === 0 ? <div className="note">无缺失项。</div> : <div className="pill-row">{chain.missing_evidence.map((m, i) => <span key={i} className="badge badge-amber">{typeof m === 'string' ? m : (m.label || m.desc || JSON.stringify(m))}</span>)}</div>}
                    </div>
                    <div>
                      <div className="bold mb8">失效条件（{chain.invalidation?.length || 0}）</div>
                      {(chain.invalidation || []).length === 0 ? <div className="note">未定义失效条件（视为证据不足）。</div> : <ul className="list-plain">{chain.invalidation.map((x, i) => <li key={i} className="small">• {typeof x === 'string' ? x : JSON.stringify(x)}</li>)}</ul>}
                    </div>
                  </div>

                  <div className="row wrap" style={{ gap: 8 }}>
                    {chain.status !== 'manual_confirmed' && chain.status !== 'system_confirmed' && chain.status !== 'expired' && (
                      <button className="btn btn-ok" disabled={!chain.confirmable} title={chain.confirm_block_reason || '确认后计入策略催化加分'} onClick={() => openReview('confirm')}><CheckCircle2 size={13} />人工确认</button>
                    )}
                    {(chain.status === 'pending' || chain.status === 'ai_inference') && <button className="btn btn-danger" onClick={() => openReview('reject')}><XCircle size={13} />否决</button>}
                    {(chain.status === 'rejected' || chain.status === 'manual_confirmed' || chain.status === 'system_confirmed') && <button className="btn" onClick={() => openReview('reopen')}><RotateCcw size={13} />重新打开复核</button>}
                    {chain.news_ids?.length > 0 && <button className="btn btn-blue" onClick={() => { setExtractIds(chain.news_ids.filter((id) => !(chain.blocked_news || []).some((b) => b.id === id))); setExtractRes(null); setExtractOpen(true) }}><Sparkles size={13} />用该组证据重新 AI 抽取</button>}
                  </div>
                  <div className="note">模型：{chain.model || '人工模板'} · 提示词 {chain.prompt_version || '—'} · 创建 {chain.created_by || '—'} · {fmt.time(chain.created_at)}。只有人工确认/系统确认的链计入 C 维度；AI 推断不直接加分。</div>
                </div>
              </Panel>
            )}
          </div>
        </div>
      )}

      <Modal open={!!review} onClose={() => !busy && setReview(null)} title={`${{ confirm: '确认因果链', reject: '否决因果链', reopen: '重新打开复核' }[review] || ''} · ${chain?.id || ''}`}
        footer={<><button className="btn" disabled={busy} onClick={() => setReview(null)}>取消</button><button className={`btn ${review === 'reject' ? 'btn-danger' : 'btn-primary'}`} disabled={busy || (review !== 'reopen' && reason.trim().length < 2)} onClick={submitReview}>{busy ? <Spinner /> : '确认提交'}</button></>}>
        <div className="col" style={{ gap: 8 }}>
          <div className="small">链条：{chain?.title}</div>
          {review === 'confirm' && <div className="callout info">确认需要满足证据门槛：无事实冲突/撤回证据、未过期；确认后计入策略 C 维度催化加分，并写入审计日志。</div>}
          {review === 'reject' && <div className="callout warn">否决后该链条不再作为催化证据，可随时重新打开复核。</div>}
          <Field label={review === 'reopen' ? '复核说明（可选）' : '复核原因（至少 2 个字）'} hint={`${reason.length} 字`}>
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} placeholder={review === 'reject' ? '例如：核心假设被公司澄清公告证伪' : '例如：政策原文与公司公告交叉验证成立'} />
          </Field>
        </div>
      </Modal>

      <Modal open={extractOpen} onClose={() => !extracting && setExtractOpen(false)} title="AI 抽取因果链（事件 → 变量 → 板块 → 个股）" width={680}
        footer={<><button className="btn" disabled={extracting} onClick={() => setExtractOpen(false)}>关闭</button><button className="btn btn-primary" disabled={extracting || extractIds.length === 0} onClick={runExtract}>{extracting ? <><Spinner />抽取中…</> : <><Sparkles size={13} />开始抽取</>}</button></>}>
        <div className="col" style={{ gap: 10 }}>
          <div className="callout">选择证据资讯（仅已核验 / 官方单源可进入；事实冲突与撤回条目禁止选择）。AI 只做因果候选抽取，生成结果为「AI 推断」，需人工确认后才计入策略加分；无密钥时由演示 Mock / 规则模板降级生成。</div>
          <div className="scroll-y" style={{ maxHeight: 240, border: '1px solid var(--line)', borderRadius: 6 }}>
            {items.filter((n) => !['fact_conflict', 'retracted'].includes(n.status)).slice(0, 24).map((n) => {
              const on = extractIds.includes(n.id)
              return (
                <label key={n.id} className="entity-item row" style={{ gap: 8, alignItems: 'flex-start' }}>
                  <input type="checkbox" checked={on} onChange={() => setExtractIds((ids) => on ? ids.filter((x) => x !== n.id) : [...ids, n.id])} style={{ width: 'auto', marginTop: 3 }} />
                  <div className="grow"><div className="small">{n.title}</div><div className="entity-meta" style={{ marginTop: 2 }}><span>{n.id}</span><span>{n.source}</span><span className={`vbadge ${(NEWS_STATUS[n.status] || [0, 'v-single'])[1]}`}>{(NEWS_STATUS[n.status] || [n.status])[0]}</span></div></div>
                </label>
              )
            })}
          </div>
          {extractRes && (
            <div className="colout col" style={{ gap: 8 }}>
              <div className="callout ok">已生成 <b>{extractRes.chain.id}</b>：{extractRes.chain.title}（状态：{extractRes.chain.status_label} · {extractRes.ai?.label || extractRes.ai?.status}）</div>
              {extractRes.ai?.degraded && <div className="callout warn">AI 输出校验未通过或不可用，已自动降级为规则模板：{extractRes.ai?.degrade_reason || extractRes.ai?.label}。生成链条已标记为 AI 推断，不直接计入策略加分。</div>}
              <div className="note">证据：{(extractRes.chain.evidence || []).map((e) => e.news_id).join('、')} · 确定性字段（强度/置信度/失效条件）来自模板与结构化校验后的输出。</div>
            </div>
          )}
          <div className="note">抽取规则：必须包含 ≥1 条证据、≥1 条反证或风险、≥1 条失效条件、≥1 条缺失证据；证据 ID 必须来自所选资讯，否则视为校验失败并降级。</div>
        </div>
      </Modal>
    </div>
  )
}
