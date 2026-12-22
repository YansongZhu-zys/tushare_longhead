import { useCallback, useEffect, useRef, useState } from 'react'

export async function api(path, opts = {}) {
  const { method = 'GET', body, raw } = opts
  const init = { method, credentials: 'same-origin', headers: {} }
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch('/api/v1' + path, init)
  } catch (e) {
    const err = new Error('无法连接后端服务，请确认服务已启动')
    err.code = 'NETWORK'
    throw err
  }
  if (raw) return res
  let data = null
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('json')) {
    try { data = await res.json() } catch (e) { data = null }
  } else {
    data = await res.text()
  }
  if (!res.ok) {
    const msg = (data && data.error && data.error.message) || (data && data.detail) || (typeof data === 'string' && data) || `请求失败（HTTP ${res.status}）`
    const err = new Error(String(msg))
    err.code = (data && data.error && data.error.code) || `HTTP_${res.status}`
    err.status = res.status
    throw err
  }
  return data
}

export function useApi(path, deps = []) {
  const [state, setState] = useState({ data: null, loading: !!path, error: null })
  const seq = useRef(0)
  const load = useCallback(async (silent = false) => {
    if (!path) { setState({ data: null, loading: false, error: null }); return }
    const my = ++seq.current
    if (!silent) setState((s) => ({ ...s, loading: s.data == null, error: null }))
    try {
      const data = await api(path)
      if (my === seq.current) setState({ data, loading: false, error: null })
    } catch (e) {
      if (my === seq.current) setState((s) => ({ ...s, loading: false, error: e.message, data: s.data }))
    }
  }, [path])
  useEffect(() => { load(false) }, [load, ...deps])
  return { ...state, reload: () => load(true), setData: (d) => setState((s) => ({ ...s, data: typeof d === 'function' ? d(s.data) : d })) }
}

export const fmt = {
  num(v, d = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
    return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d })
  },
  int(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
    return Math.round(Number(v)).toLocaleString('zh-CN')
  },
  pct(v, d = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
    const n = Number(v)
    return (n > 0 ? '+' : '') + n.toFixed(d) + '%'
  },
  sign(v, d = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
    const n = Number(v)
    return (n > 0 ? '+' : '') + n.toFixed(d)
  },
  amount(v, d = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
    const n = Number(v)
    const a = Math.abs(n)
    if (a >= 1e12) return (n / 1e12).toFixed(d) + ' 万亿'
    if (a >= 1e8) return (n / 1e8).toFixed(d) + ' 亿'
    if (a >= 1e4) return (n / 1e4).toFixed(d) + ' 万'
    return n.toFixed(0)
  },
  pctClass(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return 'flat'
    return Number(v) > 0 ? 'up' : Number(v) < 0 ? 'down' : 'flat'
  },
  time(iso) {
    if (!iso) return '—'
    const s = String(iso)
    const m = s.match(/(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)/)
    if (m) return `${m[2]}-${m[3]} ${m[4].slice(0, 5)}`
    return s.length > 16 ? s.slice(0, 16).replace('T', ' ') : s
  },
  hm(iso) {
    if (!iso) return '—'
    const m = String(iso).match(/[T ](\d{2}:\d{2})/)
    return m ? m[1] : String(iso).slice(0, 5)
  },
  md(iso) {
    if (!iso) return '—'
    const m = String(iso).match(/-(\d{2}-\d{2})/)
    return m ? m[1] : String(iso).slice(5, 10)
  },
}

export const TIER_LABEL = { core: '核心', watch: '观察', candidate: '候选', risk_excluded: '风险剔除', insufficient_data: '数据不足' }
export const TIER_CLASS = { core: 'tier-core', watch: 'tier-watch', candidate: 'tier-candidate', risk_excluded: 'tier-risk', insufficient_data: 'tier-nodata' }
export const VERIFY_LABEL = { verified: '已验证', single_source: '单源', conflict: '冲突', stale: '已过期', missing: '缺失', corrected: '已修订', provisional: '临时版', final: '最终版', revised: '已修订', unavailable: '不可用' }
export const VERIFY_CLASS = { verified: 'v-ok', single_source: 'v-single', conflict: 'v-conflict', stale: 'v-stale', missing: 'v-missing', corrected: 'v-fixed', provisional: 'v-prov', final: 'v-ok', revised: 'v-fixed', unavailable: 'v-conflict' }
export const NEWS_STATUS = { confirmed: ['已核验', 'v-ok'], official_single: ['官方单源', 'v-single'], pending: ['待确认', 'v-prov'], fact_conflict: ['事实冲突', 'v-conflict'], retracted: ['已撤回', 'v-stale'] }
export const CHAIN_STATUS = { manual_confirmed: ['人工确认', 'v-ok'], system_confirmed: ['系统确认', 'v-ok'], pending: ['待确认', 'v-prov'], ai_inference: ['AI 推断', 'v-single'], rejected: ['已否决', 'v-stale'], expired: ['已过期', 'v-stale'] }
export const REGIME_LABEL = { freeze: '冰点', repair: '修复', ferment: '扩散', climax: '高潮', retreat: '退潮' }
export const REGIME_ORDER = ['freeze', 'repair', 'ferment', 'climax', 'retreat']
