import React, { useEffect, useRef, useState } from 'react'
import * as echarts from 'echarts'
import { X, AlertTriangle, Info, CheckCircle2, Loader2, Inbox } from 'lucide-react'
import { fmt, VERIFY_LABEL, VERIFY_CLASS, TIER_LABEL, TIER_CLASS } from './api'

export function toast(message, type = 'info') {
  window.dispatchEvent(new CustomEvent('app-toast', { detail: { message: String(message), type } }))
}

export function ToastHost() {
  const [items, setItems] = useState([])
  useEffect(() => {
    const on = (e) => {
      const id = Math.random().toString(36).slice(2)
      setItems((s) => [...s.slice(-3), { id, ...e.detail }])
      setTimeout(() => setItems((s) => s.filter((x) => x.id !== id)), 4200)
    }
    window.addEventListener('app-toast', on)
    return () => window.removeEventListener('app-toast', on)
  }, [])
  return (
    <div className="toast-host">
      {items.map((it) => (
        <div key={it.id} className={`toast toast-${it.type}`}>
          {it.type === 'error' ? <AlertTriangle size={15} /> : it.type === 'ok' ? <CheckCircle2 size={15} /> : <Info size={15} />}
          <span>{it.message}</span>
        </div>
      ))}
    </div>
  )
}

export function Chart({ option, height = 260, onClick, style, className = '' }) {
  const ref = useRef(null)
  const inst = useRef(null)
  useEffect(() => {
    if (!ref.current) return
    inst.current = echarts.init(ref.current, null, { renderer: 'canvas' })
    const ro = new ResizeObserver(() => inst.current && inst.current.resize())
    ro.observe(ref.current)
    let handler = null
    if (onClick) {
      handler = (p) => onClick(p)
      inst.current.on('click', handler)
    }
    return () => {
      ro.disconnect()
      if (inst.current) { inst.current.dispose(); inst.current = null }
    }
  }, [])
  useEffect(() => {
    if (inst.current && option) inst.current.setOption(option, true)
  }, [option])
  useEffect(() => {
    if (!inst.current) return
    if (onClick) {
      inst.current.off('click')
      inst.current.on('click', (p) => onClick(p))
    }
  }, [onClick])
  return <div ref={ref} className={className} style={{ width: '100%', height, ...(style || {}) }} />
}

export const AXIS = {
  axisLine: { lineStyle: { color: '#2a364d' } },
  axisTick: { show: false },
  axisLabel: { color: '#8b9bb4', fontSize: 11 },
  splitLine: { lineStyle: { color: 'rgba(42,54,77,0.45)', type: 'dashed' } },
}
export const TOOLTIP = {
  trigger: 'axis',
  backgroundColor: 'rgba(13,19,31,0.96)',
  borderColor: '#2a364d',
  textStyle: { color: '#e6edf7', fontSize: 12 },
  axisPointer: { type: 'cross', lineStyle: { color: '#55688a' }, crossStyle: { color: '#55688a' }, label: { backgroundColor: '#33415c' } },
}

export function Loading({ text = '加载中…', height = 160 }) {
  return <div className="loading" style={{ minHeight: height }}><Loader2 size={18} className="spin" /><span>{text}</span></div>
}
export function ErrorBox({ error, onRetry }) {
  if (!error) return null
  return (
    <div className="error-box">
      <AlertTriangle size={16} />
      <div className="grow">{String(error)}</div>
      {onRetry && <button className="btn btn-sm" onClick={onRetry}>重试</button>}
    </div>
  )
}
export function Empty({ text = '暂无数据', height = 120, children }) {
  return <div className="empty" style={{ minHeight: height }}><Inbox size={22} /><div>{text}</div>{children}</div>
}
export function Panel({ title, subtitle, extra, children, className = '', pad = true, id }) {
  return (
    <section className={`panel ${className}`} id={id}>
      {(title || extra) && (
        <header className="panel-head">
          <div className="panel-title">
            <h3>{title}</h3>
            {subtitle && <span className="panel-sub">{subtitle}</span>}
          </div>
          {extra && <div className="panel-extra">{extra}</div>}
        </header>
      )}
      <div className={pad ? 'panel-body' : ''}>{children}</div>
    </section>
  )
}
export function Badge({ children, tone = 'default', title, className = '' }) {
  return <span title={title} className={`badge badge-${tone} ${className}`}>{children}</span>
}
export function VerifyBadge({ status, label }) {
  if (!status) return null
  return <span className={`vbadge ${VERIFY_CLASS[status] || 'v-single'}`} title={`数据核验状态：${label || VERIFY_LABEL[status] || status}`}>{label || VERIFY_LABEL[status] || status}</span>
}
export function TierBadge({ tier }) {
  return <span className={`vbadge ${TIER_CLASS[tier] || ''}`}>{TIER_LABEL[tier] || tier}</span>
}
export function Pct({ value, d = 2, bold = false }) {
  const cls = fmt.pctClass(value)
  return <span className={`pct ${cls} ${bold ? 'bold' : ''}`}>{fmt.pct(value, d)}</span>
}
export function Num({ value, d = 2 }) {
  const cls = fmt.pctClass(value)
  return <span className={cls}>{fmt.sign(value, d)}</span>
}
export function Tabs({ tabs, value, onChange, right }) {
  return (
    <div className="tabs-row">
      <div className="tabs">
        {tabs.map((t) => (
          <button key={t.key} className={`tab ${value === t.key ? 'active' : ''}`} onClick={() => onChange(t.key)}>
            {t.label}{t.count !== undefined && <span className="tab-count">{t.count}</span>}
          </button>
        ))}
      </div>
      {right && <div className="tabs-right">{right}</div>}
    </div>
  )
}
export function Modal({ open, onClose, title, children, footer, width = 560 }) {
  if (!open) return null
  return (
    <div className="overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose && onClose() }}>
      <div className="modal" style={{ width }}>
        <div className="modal-head"><h3>{title}</h3><button className="icon-btn" onClick={onClose}><X size={17} /></button></div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  )
}
export function Drawer({ open, onClose, title, subtitle, children, footer, width = 640 }) {
  if (!open) return null
  return (
    <div className="overlay drawer-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose && onClose() }}>
      <div className="drawer" style={{ width }}>
        <div className="drawer-head">
          <div><h3>{title}</h3>{subtitle && <div className="drawer-sub">{subtitle}</div>}</div>
          <button className="icon-btn" onClick={onClose}><X size={18} /></button>
        </div>
        <div className="drawer-body">{children}</div>
        {footer && <div className="drawer-foot">{footer}</div>}
      </div>
    </div>
  )
}
export function KV({ label, children, wide }) {
  return <div className={`kv ${wide ? 'wide' : ''}`}><span className="kv-k">{label}</span><span className="kv-v">{children}</span></div>
}
export function ScoreBar({ value, max = 100, tone }) {
  const pct = Math.max(0, Math.min(100, (Number(value || 0) / max) * 100))
  return <div className="scorebar"><div className={`scorebar-fill ${tone || ''}`} style={{ width: pct + '%' }} /></div>
}
export function Spinner({ size = 14 }) { return <Loader2 size={size} className="spin" /> }
export function Field({ label, hint, children }) {
  return <label className="field"><span className="field-label">{label}{hint && <em>{hint}</em>}</span>{children}</label>
}
export function Toggle({ checked, onChange, disabled, label }) {
  return (
    <button type="button" disabled={disabled} className={`toggle ${checked ? 'on' : ''}`} onClick={() => !disabled && onChange && onChange(!checked)} aria-pressed={checked}>
      <span className="toggle-dot" />{label && <span className="toggle-label">{label}</span>}
    </button>
  )
}
export function Spark({ data, color = '#f0b90b', width = 120, height = 32 }) {
  if (!data || data.length < 2) return <svg width={width} height={height} />
  const min = Math.min(...data), max = Math.max(...data)
  const span = max - min || 1
  const pts = data.map((v, i) => `${(i / (data.length - 1)) * width},${height - ((v - min) / span) * (height - 4) - 2}`).join(' ')
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="spark">
      <polyline points={pts} fill="none" stroke={color} strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  )
}
