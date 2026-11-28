import { useEffect, useState } from 'react'
import { getToken, type StatsSample } from './api'
import { statsUrl } from './format'

export const HISTORY = 60 // samples kept, one every two seconds: two minutes

// The server's own close codes. Retrying cannot fix any of these.
const GIVE_UP = new Set([4401, 4404, 4429])

export type Link = 'connecting' | 'live' | 'lost'

/** Follows an instance's live stats while `enabled`, reconnecting if the socket drops. */
export function useStats(id: number, enabled: boolean) {
  const [samples, setSamples] = useState<StatsSample[]>([])
  const [link, setLink] = useState<Link>('connecting')

  useEffect(() => {
    if (!enabled) return
    let socket: WebSocket | undefined
    let retry: ReturnType<typeof setTimeout> | undefined
    let delay = 1000
    let stopped = false

    const connect = () => {
      setLink('connecting')
      socket = new WebSocket(statsUrl(id))
      // The token goes in the first message, not the URL, which would end up in server logs.
      socket.onopen = () => socket?.send(JSON.stringify({ token: getToken() }))
      socket.onmessage = (event) => {
        delay = 1000
        setLink('live')
        const sample: StatsSample = JSON.parse(event.data)
        setSamples((old) => [...old.slice(-(HISTORY - 1)), sample])
      }
      socket.onclose = (event) => {
        if (stopped) return
        setLink('lost')
        if (GIVE_UP.has(event.code)) return
        retry = setTimeout(connect, delay)
        delay = Math.min(delay * 2, 15_000)
      }
    }

    setSamples([])
    connect()
    return () => {
      stopped = true
      clearTimeout(retry)
      socket?.close()
    }
  }, [id, enabled])

  return { samples, link }
}
