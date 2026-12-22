'use client'

import {useEffect, useRef} from 'react'
import {mountCsr} from '../../csr'

export default function CsrPage() {
  const root = useRef(null)
  const mounted = useRef(false)

  useEffect(() => {
    if (mounted.current) return
    mounted.current = true
    mountCsr(root.current)
  }, [])

  return <div ref={root} id="app" />
}
