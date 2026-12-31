// A mixed round must retain at least one model resident and one rule resident.
function fitMixed(n, value) {
  const k = Number.isInteger(value) && value >= 1 ? value : Math.ceil(n / 5)
  return Math.max(1, Math.min(n - 1, k))
}
export function suggestedMixed(c) {
  const k = Number.isInteger(c.limit) && c.limit > 0 && c.limit < c.n ? c.limit : c.lastMixedLimit
  return fitMixed(c.n, k)
}
export function chooseParticipation(c, method, k) {
  if (!['abm', 'all', 'mixed'].includes(method)) return false
  if (method === 'mixed' && (!Number.isInteger(k) || k < 1 || k >= c.n)) return false
  const previous = c.mode === 'hybrid' && Number.isInteger(c.limit) && c.limit > 0 && c.limit < c.n
  if (method === 'mixed') c.lastMixedLimit = k
  else if (previous) c.lastMixedLimit = c.limit
  c.limit = method === 'all' ? c.n : method === 'mixed' ? k : suggestedMixed(c)
  c.mode = method === 'abm' ? 'abm' : 'hybrid'
  c.confirmed = false
  return true
}
export function resizeParticipation(c, n) {
  if (!Number.isInteger(n) || n < 2 || n > 1000) throw Error('居民人数必须是 2 到 1000 的整数')
  const full = c.mode === 'hybrid' && c.limit === c.n
  const previous = full ? c.lastMixedLimit : c.limit
  const k = fitMixed(n, previous)
  c.n = n
  if (Number.isInteger(previous) && previous > 0) c.lastMixedLimit = k
  c.limit = full ? n : k
  c.confirmed = false
}
export function trialParticipation(c, n = 5) {
  const mixed = c.mode === 'hybrid' && c.limit < c.n
  const k = fitMixed(n, Math.round(n * c.limit / c.n))
  resizeParticipation(c, n)
  chooseParticipation(c, mixed ? 'mixed' : 'all', k)
}
export function mixPresetSlots(preset, n) {
  if (preset === 'abm') return 0
  if (preset === 'full') return n
  const ratio = preset === 'leaders' ? 0.12 : 0.25
  const cap = preset === 'leaders' ? 25 : 40
  return Math.max(1, Math.min(n - 1, cap, Math.round(n * ratio)))
}
export function applyMixPreset(c, preset) {
  if (preset === 'abm') {
    c.mix_preset = 'abm'
    chooseParticipation(c, 'abm', 0)
    return true
  }
  if (preset === 'full') {
    c.mix_preset = 'full'
    c.split = [50, 30, 20]
    chooseParticipation(c, 'all', c.n)
    return true
  }
  if (preset === 'leaders' || preset === 'balanced') {
    c.mix_preset = preset
    c.split = preset === 'leaders' ? [70, 20, 10] : [50, 30, 20]
    chooseParticipation(c, 'mixed', mixPresetSlots(preset, c.n))
    return true
  }
  return false
}
