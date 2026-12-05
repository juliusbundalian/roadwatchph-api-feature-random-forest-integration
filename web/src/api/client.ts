import ky from 'ky'

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'

export const api = ky.create({
  prefix: API_BASE,
  headers: {
    'Content-Type': 'application/json',
  },
})

export function getDeviceApi(apiKey: string) {
  return ky.create({
    prefix: API_BASE,
    headers: {
      'Content-Type': 'application/json',
      'X-Device-API-Key': apiKey,
    },
  })
}
