import type { SshConfig } from "@/api"

export const STAGE_LABELS: Record<string, string> = {
  draft: "草稿",
  queued: "排队中",
  dispatching: "分发素材",
  selecting: "挑选关键帧",
  poses: "求解相机位姿",
  training: "训练 3DGS",
  packing: "打包查看器",
  ready: "已完成",
  failed: "失败",
  canceled: "已停止",
}

export const PIPELINE_STAGES = [
  "queued",
  "dispatching",
  "selecting",
  "poses",
  "training",
  "packing",
] as const

export const METHOD_LABELS: Record<string, string> = {
  diverse: "清晰且视角分散",
  sharp: "优先清晰度",
  novel: "优先视角差异",
  uniform: "均匀取帧",
}

export const TRAINER_LABELS: Record<string, string> = {
  brush: "Brush",
  splatfacto: "Splatfacto",
}

export const ASSET_LABELS: Record<string, { label: string; desc: string }> = {
  "viewer.html": { label: "高清离线查看器", desc: "完整资产独立 HTML" },
  "lite.html": { label: "流畅离线查看器", desc: "减量 35% 资产独立 HTML" },
  "scene.sog": { label: "SOG 分发资产", desc: "量化压缩格式" },
  "scene.ply": { label: "PLY 原始点云", desc: "完整 Gaussian 系数" },
  "cover.jpg": { label: "场景封面", desc: "代表视角缩略图" },
  "metrics.json": { label: "重建指标", desc: "配准与耗时 JSON" },
}

export function isRunningStage(stage: string): boolean {
  return (PIPELINE_STAGES as readonly string[]).includes(stage)
}

export function stagePercent(stage: string): number {
  if (stage === "ready") return 100
  const idx = (PIPELINE_STAGES as readonly string[]).indexOf(stage)
  if (idx < 0) return 0
  return Math.round(((idx + 0.5) / PIPELINE_STAGES.length) * 100)
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—"
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

export function formatSeconds(sec: number | undefined | null): string {
  if (sec === undefined || sec === null || !Number.isFinite(sec)) return "—"
  if (sec < 60) return `${sec.toFixed(1)}s`
  const total = Math.round(sec)
  return `${Math.floor(total / 60)}m ${total % 60}s`
}

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // Fall back to execCommand on non-HTTPS LAN origins
  }
  const area = document.createElement("textarea")
  area.value = text
  area.style.position = "fixed"
  area.style.opacity = "0"
  document.body.appendChild(area)
  area.select()
  try {
    return document.execCommand("copy")
  } catch {
    return false
  } finally {
    area.remove()
  }
}

export function formatTimestamp(utc: string): string {
  const time = new Date(utc.replace(" ", "T") + (utc.endsWith("Z") ? "" : "Z"))
  if (Number.isNaN(time.getTime())) return utc
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(time)
}

/**
 * Parse a copied cloud-GPU SSH login snippet such as:
 *   ssh -p 31245 root@connect.westb.seetacloud.com
 *   ssh root@10.0.0.12 -p 2222
 */
export function parseSshSnippet(raw: string): Partial<SshConfig> | null {
  const text = raw.trim()
  if (!text) return null
  const portMatch = text.match(/(?:^|\s)-p\s*(\d{1,5})(?:\s|$)/)
  const targetMatch = text.match(/([A-Za-z0-9._-]+)@([A-Za-z0-9._:-]+)/)
  if (!targetMatch) return null
  const port = portMatch ? Number(portMatch[1]) : 22
  return {
    user: targetMatch[1],
    host: targetMatch[2],
    port: port >= 1 && port <= 65535 ? port : 22,
  }
}

export function buildManualCommands(cfg: {
  host: string
  port: number
  user: string
  remotePort: number
  localPort: number
  gpuIndex: string
  remoteDir: string
}) {
  const host = cfg.host || "gpu.example.com"
  const user = cfg.user || "root"
  const dir = cfg.remoteDir || "~/mobilegs-worker"
  const gpuFlag = cfg.gpuIndex ? ` --gpu ${cfg.gpuIndex}` : ""
  const bootstrap = [
    `# 1. 在远端 GPU 服务器准备环境并启动 Worker（仅监听 127.0.0.1:${cfg.remotePort}）`,
    `cd ${dir}`,
    `MGS_WORKER_KEY="<你的节点凭据>" bash scripts/bootstrap-worker.sh --port ${cfg.remotePort}${gpuFlag}`,
  ].join("\n")

  const tunnel = [
    `# 2. 在本地电脑建立加密隧道（把远端 ${cfg.remotePort} 映射到本地 ${cfg.localPort}）`,
    `ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \\`,
    `  -L 127.0.0.1:${cfg.localPort}:127.0.0.1:${cfg.remotePort} \\`,
    `  -p ${cfg.port} ${user}@${host}`,
  ].join("\n")

  return { bootstrap, tunnel }
}
