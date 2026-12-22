import { useEffect, useRef } from 'react'

const listeners = new Set()
export const rt = {
  subscribe(fn) {
    listeners.add(fn)
    return () => listeners.delete(fn)
  },
  emit(env) {
    listeners.forEach((fn) => { try { fn(env) } catch (e) { /* ignore listener errors */ } })
  },
}

export function useRealtime(handler) {
  const ref = useRef(handler)
  ref.current = handler
  useEffect(() => {
    const fn = (env) => ref.current && ref.current(env)
    return rt.subscribe(fn)
  }, [])
}
