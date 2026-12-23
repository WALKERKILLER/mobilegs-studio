export type SshConfig = {
  host: string
  port: number
  user: string
  key_path?: string | null
  gpu_index?: string | null
  remote_port: number
  remote_dir: string
  local_port?: number | null
}

export type GpuTelemetry = {
  name: string
  memory_total_mb?: number
  memory_used_mb?: number
  utilization?: number
}

export type NodeRecord = {
  id: string
  name: string
  origin: string
  enabled: boolean
  transport: "direct" | "ssh"
  ssh: SshConfig | null
  has_credential: boolean
  tunnel_active: boolean
  provision_status: "idle" | "running" | "succeeded" | "failed"
  active_scene: { id: string; name: string; stage: string } | null
}

export type ProbeResult = {
  state: "testing" | "ok" | "fail"
  text: string
  trainer?: string
  pruning?: boolean
  busy?: boolean
  active_run?: string | null
  gpu?: GpuTelemetry | null
  splat_gpu?: string | null
}

export type ProvisionState = {
  status: "idle" | "running" | "succeeded" | "failed"
  step: string | null
  error: string | null
  logs: string[]
  updated_at?: number
}

export type SceneSummary = {
  id: string
  name: string
  stage: string
  error: string | null
  method: "diverse" | "sharp" | "novel" | "uniform"
  budget: number
  prune: boolean
  created: string
  preview?: number
  node?: string | null
  published?: boolean
}

export type SceneAsset = { name: string; bytes: number }

export type SceneMetrics = {
  candidates?: number
  selected?: number
  registered?: number
  reprojection_error_px?: number | null
  orbit_sectors?: number[]
  splats?: number
  trainer?: string
  steps?: number
  elapsed?: Record<string, number>
  ply_bytes?: number
  sog_bytes?: number
  wide_sift?: boolean
  sparse_models?: number
  video_duration_s?: number | null
  [key: string]: unknown
}

export type SceneDetail = SceneSummary & {
  history: { stage: string; at: string }[]
  assets: SceneAsset[]
  metrics: SceneMetrics | null
  public_path: string | null
}

export type PreviewData = {
  rev: number
  kind?: "sparse" | "splats"
  candidates?: number
  views?: number
  registered?: number
  step?: number
  steps?: number
  count?: number
  points?: string
  cameras?: number[][]
  tile?: [number, number]
  columns?: number
}

export type CaptureLimits = {
  images: string[]
  videos: string[]
  min_images: number
  max_files: number
  max_bytes: number
  max_video_seconds: number
}

export type NodePayload = {
  name: string
  transport: "direct" | "ssh"
  origin?: string
  enabled: boolean
  credential?: string
  ssh?: SshConfig
}

function extractErrorDetail(data: unknown, fallback: string): string {
  if (!data || typeof data !== "object") return fallback
  const raw = (data as { detail?: unknown }).detail
  if (typeof raw === "string" && raw.trim()) return raw
  if (Array.isArray(raw) && raw.length > 0) {
    const first = raw[0] as { msg?: unknown } | undefined
    if (typeof first?.msg === "string" && first.msg.trim()) {
      return first.msg.replace(/^Value error, /, "")
    }
  }
  return fallback
}

export class AdminApi {
  readonly token: string
  private readonly onUnauthorized: () => void

  constructor(token: string, onUnauthorized: () => void) {
    this.token = token
    this.onUnauthorized = onUnauthorized
  }

  private headers(extra?: Record<string, string>) {
    return { Authorization: `Bearer ${this.token}`, ...extra }
  }

  async json<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    const r = await fetch("/v1/admin/" + path, {
      method,
      headers: this.headers(
        body === undefined ? undefined : { "Content-Type": "application/json" }
      ),
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!r.ok) {
      const data = await r.json().catch(() => ({}))
      if (r.status === 401) this.onUnauthorized()
      throw new Error(extractErrorDetail(data, `服务器没有完成请求（${r.status}）`))
    }
    return r.json() as Promise<T>
  }

  async blob(path: string, signal?: AbortSignal): Promise<Blob> {
    const r = await fetch("/v1/admin/" + path, {
      headers: this.headers(),
      signal,
    })
    if (!r.ok) {
      if (r.status === 401) this.onUnauthorized()
      throw new Error(`资源加载失败（${r.status}）`)
    }
    return r.blob()
  }

  async uploadMedia(
    sceneId: string,
    index: number,
    file: File,
    onProgress?: (loaded: number) => void
  ): Promise<void> {
    const dot = file.name.lastIndexOf(".")
    const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : ""
    await new Promise<void>((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open(
        "PUT",
        `/v1/admin/scenes/${sceneId}/media/${index}?ext=${encodeURIComponent(ext)}`
      )
      xhr.setRequestHeader("Authorization", `Bearer ${this.token}`)
      xhr.upload.onprogress = (ev) => {
        if (onProgress) onProgress(ev.loaded)
      }
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve()
        } else {
          if (xhr.status === 401) this.onUnauthorized()
          try {
            const data = JSON.parse(xhr.responseText)
            reject(new Error(extractErrorDetail(data, `上传失败（${xhr.status}）`)))
          } catch {
            reject(new Error(`上传失败（${xhr.status}）`))
          }
        }
      }
      xhr.onerror = () => reject(new Error("网络中断，上传失败"))
      xhr.send(file)
    })
  }
}
