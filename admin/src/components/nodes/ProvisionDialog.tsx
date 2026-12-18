import { useEffect, useRef, useState } from "react"
import {
  Cable,
  CheckCircle2,
  LoaderCircle,
  Play,
  Terminal,
  XCircle,
} from "lucide-react"
import type { AdminApi, NodeRecord, ProvisionState } from "@/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/primitives"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

const STEPS = [
  { id: "uploading", label: "上传运行包" },
  { id: "bootstrapping", label: "准备环境 & 启动 Worker" },
  { id: "tunneling", label: "建立本地 SSH 隧道" },
  { id: "ready", label: "就绪" },
]

export function ProvisionDialog({
  api,
  node,
  onClose,
  onDone,
}: {
  api: AdminApi
  node: NodeRecord
  onClose: () => void
  onDone: () => void
}) {
  const [state, setState] = useState<ProvisionState>({
    status: "idle",
    step: null,
    error: null,
    logs: [],
  })
  const [password, setPassword] = useState("")
  const [workerKey, setWorkerKey] = useState("")
  const [launching, setLaunching] = useState(false)
  const [localError, setLocalError] = useState("")
  const [pollEpoch, setPollEpoch] = useState(0)
  const logRef = useRef<HTMLPreElement>(null)
  const onDoneRef = useRef(onDone)
  const notifiedRef = useRef(false)
  onDoneRef.current = onDone

  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setTimeout> | null = null

    const poll = async () => {
      try {
        const res = await api.json<ProvisionState>(`nodes/${node.id}/provision`)
        if (!alive) return
        setState(res)
        if (res.status === "succeeded") {
          if (!notifiedRef.current) {
            notifiedRef.current = true
            onDoneRef.current()
          }
          return
        }
        if (res.status === "failed" || res.status === "idle") {
          return
        }
      } catch {
        // Retry briefly while running
      }
      if (alive) {
        timer = setTimeout(() => void poll(), 1500)
      }
    }

    void poll()
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
    }
  }, [api, node.id, pollEpoch])

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight
    }
  }, [state.logs])

  const activeIdx = STEPS.findIndex((s) => s.id === state.step)

  async function triggerProvision() {
    setLaunching(true)
    setLocalError("")
    notifiedRef.current = false
    try {
      const next = await api.json<ProvisionState>(`nodes/${node.id}/provision`, "POST", {
        ssh_password: password || undefined,
        credential: workerKey || undefined,
      })
      setState(next)
      setPassword("")
      setWorkerKey("")
      setPollEpoch((n) => n + 1)
    } catch (e) {
      setLocalError(e instanceof Error ? e.message : "启动部署失败")
    } finally {
      setLaunching(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[720px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Terminal className="size-4" />
            远端环境部署 · {node.name}
          </DialogTitle>
          <DialogDescription className="font-mono">
            {node.ssh
              ? `${node.ssh.user}@${node.ssh.host}:${node.ssh.port} → ${node.origin} (GPU: ${node.ssh.gpu_index || "all"})`
              : node.origin}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 px-5 py-4">
          <div className="grid grid-cols-4 gap-2">
            {STEPS.map((s, idx) => {
              const done =
                state.status === "succeeded" ||
                (activeIdx >= 0 && idx < activeIdx)
              const current = state.status === "running" && s.id === state.step
              const failed = state.status === "failed" && s.id === state.step
              return (
                <div
                  key={s.id}
                  className={`flex items-center gap-1.5 rounded-md border px-2.5 py-2 text-xs ${
                    done
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : current
                        ? "border-blue-500/40 bg-blue-500/10 text-blue-700 dark:text-blue-300"
                        : failed
                          ? "border-destructive/40 bg-destructive/10 text-destructive"
                          : "bg-muted/30 text-muted-foreground"
                  }`}
                >
                  {done ? (
                    <CheckCircle2 className="size-3.5 shrink-0" />
                  ) : current ? (
                    <LoaderCircle className="size-3.5 shrink-0 animate-spin" />
                  ) : failed ? (
                    <XCircle className="size-3.5 shrink-0" />
                  ) : (
                    <span className="inline-flex size-4 shrink-0 items-center justify-center rounded-full border text-[10px]">
                      {idx + 1}
                    </span>
                  )}
                  <span className="truncate font-medium">{s.label}</span>
                </div>
              )
            })}
          </div>

          <div className="grid grid-cols-2 gap-3 rounded-md border bg-muted/30 p-3">
            <div className="space-y-1">
              <Label htmlFor="prov-pass">SSH 密码（若非免密私钥）</Label>
              <Input
                id="prov-pass"
                type="password"
                autoComplete="off"
                placeholder="仅用于本次执行，不落盘"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={state.status === "running"}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="prov-key">自定义 Worker 凭据（可选）</Label>
              <Input
                id="prov-key"
                type="password"
                autoComplete="off"
                placeholder="留空则沿用或自动生成"
                value={workerKey}
                onChange={(e) => setWorkerKey(e.target.value)}
                disabled={state.status === "running"}
              />
            </div>
          </div>

          <div className="overflow-hidden rounded-md border bg-zinc-950">
            <div className="flex items-center justify-between border-b border-zinc-800 px-3 py-1.5 text-[11px] text-zinc-400">
              <span>部署输出（凭据已脱敏）</span>
              <Badge
                variant={
                  state.status === "succeeded"
                    ? "secondary"
                    : state.status === "failed"
                      ? "destructive"
                      : "outline"
                }
                className="text-[10px]"
              >
                {state.status === "idle"
                  ? "未运行"
                  : state.status === "running"
                    ? "执行中"
                    : state.status === "succeeded"
                      ? "部署成功"
                      : "部署失败"}
              </Badge>
            </div>
            <pre
              ref={logRef}
              className="h-64 overflow-y-auto p-3 font-mono text-[11px] leading-relaxed text-zinc-200 whitespace-pre-wrap break-all"
            >
              {state.logs.length > 0
                ? state.logs.join("\n")
                : "点击下方「开始自动部署」将推送 Worker 运行包、安装 Brush/COLMAP/splat-transform 并拉起加密 SSH 隧道。"}
            </pre>
          </div>

          {(state.error || localError) && (
            <div
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              {localError || state.error}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            关闭
          </Button>
          {state.status === "succeeded" && (
            <Button type="button" variant="secondary" onClick={onClose}>
              <Cable className="size-3.5" />
              完成并返回节点列表
            </Button>
          )}
          <Button
            type="button"
            disabled={launching || state.status === "running"}
            onClick={() => void triggerProvision()}
          >
            {launching || state.status === "running" ? (
              <LoaderCircle className="size-3.5 animate-spin" />
            ) : (
              <Play className="size-3.5" />
            )}
            {state.status === "running" ? "部署进行中…" : "开始自动部署"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
