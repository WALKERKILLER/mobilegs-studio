import { type FormEvent, useRef, useState } from "react"
import { FileVideo, Image as ImageIcon, LoaderCircle, Upload } from "lucide-react"
import type { AdminApi, CaptureLimits } from "@/api"
import { formatBytes, METHOD_LABELS } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label, Progress } from "@/components/ui/primitives"
import { Switch } from "@/components/ui/switch"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

function defaultSceneName() {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, "0")
  return `Web 导入 ${d.getMonth() + 1}-${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function NewSceneDialog({
  open,
  api,
  limits,
  onClose,
  onCreated,
}: {
  open: boolean
  api: AdminApi
  limits: CaptureLimits | null
  onClose: () => void
  onCreated: (sceneId: string) => void
}) {
  const [name, setName] = useState(defaultSceneName)
  const [method, setMethod] = useState<"diverse" | "sharp" | "novel" | "uniform">("diverse")
  const [budgetText, setBudgetText] = useState("80")
  const [prune, setPrune] = useState(false)
  const [files, setFiles] = useState<File[]>([])
  const [error, setError] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [progress, setProgress] = useState(0)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const totalBytes = files.reduce((acc, f) => acc + f.size, 0)
  const maxBytes = limits?.max_bytes ?? 4 * 1024 * 1024 * 1024

  function validateFiles(picked: File[]): string {
    if (!picked.length) return "请选择一段视频，或至少 3 张照片。"
    const exts = picked.map((f) => {
      const idx = f.name.lastIndexOf(".")
      return idx >= 0 ? f.name.slice(idx).toLowerCase() : ""
    })
    const videoTypes = limits?.videos ?? [".mp4", ".mov", ".m4v"]
    const imageTypes = limits?.images ?? [".jpg", ".jpeg", ".png", ".webp"]
    const minImages = limits?.min_images ?? 3
    const maxFiles = limits?.max_files ?? 240
    const isVideo = picked.length === 1 && videoTypes.includes(exts[0])
    const isPhotos =
      picked.length >= minImages && exts.every((ext) => imageTypes.includes(ext))
    if ((!isVideo && !isPhotos) || picked.length > maxFiles) {
      return `请上传 1 段视频（${videoTypes.join("/")}），或 ${minImages}–${maxFiles} 张照片（${imageTypes.join("/")}）。`
    }
    if (picked.some((f) => f.size === 0)) return "存在 0 字节空文件，请重新选择。"
    const bytes = picked.reduce((acc, f) => acc + f.size, 0)
    if (bytes > maxBytes) return `素材总计超过 ${formatBytes(maxBytes)} 上限。`
    return ""
  }

  function handlePick(list: FileList | null) {
    if (!list) return
    const arr = Array.from(list)
    setFiles(arr)
    setError(validateFiles(arr))
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const checkErr = validateFiles(files)
    if (checkErr) {
      setError(checkErr)
      return
    }
    const parsedBudget = Math.max(3, Math.min(120, Math.round(Number(budgetText) || 80)))
    setSubmitting(true)
    setError("")
    setProgress(2)
    let createdId: string | null = null
    try {
      const created = await api.json<{ id: string }>("scenes", "POST", {
        name: name.trim(),
        method,
        budget: parsedBudget,
        prune,
      })
      createdId = created.id
      let uploadedBefore = 0
      for (let i = 0; i < files.length; i++) {
        const f = files[i]
        await api.uploadMedia(created.id, i, f, (loaded) => {
          const pct = Math.min(95, Math.round(((uploadedBefore + loaded) / Math.max(totalBytes, 1)) * 95))
          setProgress(pct)
        })
        uploadedBefore += f.size
      }
      await api.json(`scenes/${created.id}/submit`, "POST")
      setProgress(100)
      onCreated(created.id)
      onClose()
    } catch (err) {
      if (createdId) {
        void api.json(`scenes/${createdId}`, "DELETE").catch(() => {})
      }
      setError(err instanceof Error ? err.message : "创建或上传失败")
    } finally {
      setSubmitting(false)
    }
  }

  const isVideoSelection =
    files.length === 1 && /\.(mp4|mov|m4v)$/i.test(files[0].name)

  return (
    <Dialog open={open} onOpenChange={(next) => !next && !submitting && onClose()}>
      <DialogContent className="max-w-[540px]">
        <DialogHeader>
          <DialogTitle>从 Web 发起重建任务</DialogTitle>
          <DialogDescription>
            上传一段环绕视频或 3–240 张照片，任务会立即进入调度队列并分配至空闲算力节点。
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="flex flex-col">
          <div className="space-y-4 px-5 py-4">
            <div className="space-y-1.5">
              <Label htmlFor="scene-name">场景名称</Label>
              <Input
                id="scene-name"
                required
                maxLength={80}
                value={name}
                onChange={(e) => setName(e.target.value)}
                disabled={submitting}
              />
            </div>

            <div className="space-y-1.5">
              <Label>采集素材</Label>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".mp4,.mov,.m4v,.jpg,.jpeg,.png,.webp"
                className="hidden"
                onChange={(e) => handlePick(e.target.files)}
              />
              <div
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault()
                  if (!submitting) handlePick(e.dataTransfer.files)
                }}
                onClick={() => !submitting && fileInputRef.current?.click()}
                className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed bg-muted/30 px-4 py-6 text-center transition-colors hover:bg-muted/50"
              >
                {files.length > 0 ? (
                  <>
                    {isVideoSelection ? (
                      <FileVideo className="size-6 text-primary" />
                    ) : (
                      <ImageIcon className="size-6 text-primary" />
                    )}
                    <div className="text-xs font-medium">
                      {isVideoSelection
                        ? files[0].name
                        : `已选择 ${files.length} 张照片`}
                    </div>
                    <div className="font-mono text-[11px] text-muted-foreground tabular-nums">
                      共 {formatBytes(totalBytes)} / 上限 {formatBytes(maxBytes)} · 点击可重新选择
                    </div>
                  </>
                ) : (
                  <>
                    <Upload className="size-5 text-muted-foreground" />
                    <div className="text-xs font-medium">拖拽或点击选择视频 / 多张照片</div>
                    <div className="text-[11px] text-muted-foreground">
                      支持 MP4 / MOV / M4V 或 3–240 张 JPG / PNG / WebP（≤ {formatBytes(maxBytes)}）
                    </div>
                  </>
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="scene-method">选帧策略</Label>
                <select
                  id="scene-method"
                  disabled={submitting}
                  value={method}
                  onChange={(e) =>
                    setMethod(e.target.value as "diverse" | "sharp" | "novel" | "uniform")
                  }
                  className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-xs shadow-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {Object.entries(METHOD_LABELS).map(([k, label]) => (
                    <option key={k} value={k}>
                      {label} ({k})
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="scene-budget">视角预算（3–120 帧）</Label>
                <Input
                  id="scene-budget"
                  type="number"
                  min={3}
                  max={120}
                  disabled={submitting}
                  className="font-mono text-xs tabular-nums"
                  value={budgetText}
                  onChange={(e) => setBudgetText(e.target.value)}
                />
              </div>
            </div>

            <div className="flex items-center justify-between rounded-md border px-3 py-2.5">
              <div>
                <p className="text-xs font-medium">启用 PUP-3DGS 剪枝精简</p>
                <p className="text-[11px] text-muted-foreground">
                  需要算力节点已配置 PUP-3DGS；会先训练更长步数再按灵敏度剪枝
                </p>
              </div>
              <Switch
                checked={prune}
                onCheckedChange={setPrune}
                disabled={submitting}
              />
            </div>

            {submitting && (
              <div className="space-y-1.5">
                <div className="flex justify-between text-xs text-muted-foreground">
                  <span>正在上传并提交队列…</span>
                  <span className="font-mono tabular-nums">{progress}%</span>
                </div>
                <Progress value={progress} />
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
              >
                {error}
              </div>
            )}
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={submitting}
              onClick={onClose}
            >
              取消
            </Button>
            <Button type="submit" disabled={submitting || files.length === 0}>
              {submitting && <LoaderCircle className="size-3.5 animate-spin" />}
              {submitting ? "正在提交…" : "上传并开始重建"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
