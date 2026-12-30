import {randomUUID} from 'node:crypto'

export function conversation(exec) {
  const session = exec.agent?.session
  const events = session?.snapshotEvents?.() ?? session?.events ?? []
  const user = events.findLast(e => e.type === 'user/message' && e.data?.source?.kind === 'user')
  const content = user?.data.content
  const source = Array.isArray(content)
    ? content.filter(part => part.type === 'text').map(part => part.text).join(' ')
    : typeof content === 'string' ? content : ''
  const header = session?.header
  const sessionId = header?.origin === 'subagent' && header.parentSession
    ? header.parentSession : session?.id ?? exec.agent?.id
  if (!sessionId) throw new Error('无法识别会话，已停止访问本地牌阵。')
  return {
    profile: 'dsh/' + (JSON.stringify([process.env.TAROT_PLUGIN_PROFILE || 'local',sessionId])),
    turn: [sessionId, user?.seq ?? user?.data?.id ?? (user ? events.lastIndexOf(user) : randomUUID())],
    source, callId:exec.callId ?? exec.id, agent: exec.agent, signal: exec.signal,
  }
}
