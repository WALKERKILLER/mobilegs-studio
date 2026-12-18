import { useCallback, useEffect, useState } from "react"
import {
  BarChart3,
  Box,
  Check,
  Copy,
  Download,
  Eye,
  Globe,
  History,
  Image as ImageIcon,
  LoaderCircle,
  Pencil,
  RotateCw,
  Square,
  Trash2,
} from "lucide-react"
import type { AdminApi, NodeRecord, PreviewData, SceneDetail } from "@/api"
import {
  ASSET_LABELS,
  copyToClipboard,
  formatBytes,
  formatSeconds,
  formatTimestamp,
  isRunningStage,
  METHOD_LABELS,
  PIPELINE_STAGES,
  STAGE_LABELS,
  stagePercent,
} from "@/lib/format"
import { LivePreviewCanvas } from "@/components/live/LivePreviewCanvas"
import { ArtifactViewer } from "@/components/scenes/ArtifactViewer"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Progress, Separator } from "@/components/ui/primitives"
import { Switch } from "@/components/ui/switch"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"

export function SceneDetailSheet({
  api,
  sceneId,
  nodes,
  onClose,
  onChanged,
}: {
  api: AdminApi
  sceneId: string | null
  nodes: NodeRecord[]
  onClose: () => void
  onChanged: () => void
}) {
  const [detail, setDetail] = useState<SceneDetail | null>(null)
  const [preview, setPreview] = useState<PreviewData | null>(null)
  const [viewsUrl, setViewsUrl] = useState<string | null>(null)
  const [coverUrl, setCoverUrl] = useState<string | null>(null)
  const [viewerVariant, setViewerVariant] = useState<"viewer.html" | "lite.html">("viewer.html")
  const [tab, setTab] = useState("overview")
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [renaming, setRenaming] = useState(false)
  const [draftName, setDraftName] = useState("")
  const [copiedShare, setCopiedShare] = useState(false)

  const loadDetail = useCallback(async () => {
    if (!sceneId) return
    try {
      const data = await api.json<SceneDetail>(`scenes/${sceneId}`)
      setDetail(data)
      setError("")
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载场景详情失败")
    }
  }, [api, sceneId])

  useEffect(() => {
    setError("")
    setPreview(null)
    setViewsUrl(null)
    setCoverUrl(null)
    if (!sceneId) {
      setDetail(null)
      return
    }
    setLoading(true)
    setTab("overview")
    setRenaming(false)
    void loadDetail().finally(() => setLoading(false))
  }, [sceneId, loadDetail])

  // Poll detail & live preview while running
  useEffect(() => {
    if (!sceneId || !detail) return
    let alive = true
    const running = isRunningStage(detail.stage)
    const fetchPreview = async () => {
      try {
        const p = await api.json<PreviewData>(`scenes/${sceneId}/preview/preview.json`)
        if (alive) setPreview(p)
      } catch {
        if (alive) setPreview(null)
      }
    }
    void fetchPreview()
    if (!running) return () => {
      alive = false
    }
    const timer = setInterval(() => {
      void loadDetail()
      void fetchPreview()
    }, 3000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [api, sceneId, detail?.stage, loadDetail])

  // Load views.jpg contact sheet when preview reports views
  useEffect(() => {
    if (!sceneId || !preview?.views) {
      setViewsUrl(null)
      return
    }
    const ctrl = new AbortController()
    let created: string | null = null
    api
      .blob(`scenes/${sceneId}/preview/views.jpg`, ctrl.signal)
      .then((b) => {
        if (ctrl.signal.aborted) return
        created = URL.createObjectURL(b)
        setViewsUrl(created)
      })
      .catch(() => {})
    return () => {
      ctrl.abort()
      if (created) URL.revokeObjectURL(created)
    }
  }, [api, sceneId, preview?.views])

  // Load cover.jpg when ready
  useEffect(() => {
    if (!sceneId || detail?.stage !== "ready") {
      setCoverUrl(null)
      return
    }
    const ctrl = new AbortController()
    let created: string | null = null
    api
      .blob(`scenes/${sceneId}/assets/cover.jpg`, ctrl.signal)
      .then((b) => {
        if (ctrl.signal.aborted) return
        created = URL.createObjectURL(b)
        setCoverUrl(created)
      })
      .catch(() => {})
    return () => {
      ctrl.abort()
      if (created) URL.revokeObjectURL(created)
    }
  }, [api, sceneId, detail?.stage])

  async function downloadAsset(name: string) {
    if (!sceneId || !detail) return
    try {
      const blob = await api.blob(`scenes/${sceneId}/assets/${name}`)
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `${detail.name}-${name}`
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e) {
      setError(e instanceof Error ? e.message : "下载失败")
    }
  }

  async function runAction(fn: () => Promise<void>) {
    setBusy(true)
    setError("")
    try {
      await fn()
      await loadDetail()
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败")
    } finally {
      setBusy(false)
    }
  }

  const assignedNode = detail?.node
    ? nodes.find((n) => n.id === detail.node)
    : null
  const isReady = detail?.stage === "ready"
  const isRunning = detail ? isRunningStage(detail.stage) : false
  const metrics = detail?.metrics
  const sectors = Array.isArray(metrics?.orbit_sectors) ? metrics.orbit_sectors : null
  const maxSector = sectors ? Math.max(1, ...sectors) : 1
  const shareUrl =
    detail?.public_path ? `${window.location.origin}${detail.public_path}` : null

  return (
    <Dialog open={Boolean(sceneId)} onOpenChange={(next) => !next && onClose()}>
      <DialogContent side="right">
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2">
            {renaming && detail ? (
              <form
                className="flex items-center gap-1.5"
                onSubmit={(e) => {
                  e.preventDefault()
                  void runAction(async () => {
                    await api.json(`scenes/${detail.id}`, "PATCH", {
                      name: draftName.trim(),
                    })
                    setRenaming(false)
                  })
                }}
              >
                <Input
                  value={draftName}
                  onChange={(e) => setDraftName(e.target.value)}
                  className="h-7 w-60 text-sm"
                  autoFocus
                  maxLength={80}
                />
                <Button size="xs" type="submit" disabled={busy || !draftName.trim()}>
                  保存
                </Button>
                <Button
                  size="xs"
                  type="button"
                  variant="ghost"
                  onClick={() => setRenaming(false)}
                >
                  取消
                </Button>
              </form>
            ) : (
              <>
                <DialogTitle>{detail?.name ?? "场景详情"}</DialogTitle>
                {detail && (
                  <Button
                    type="button"
                    size="icon-xs"
                    variant="ghost"
                    aria-label="重命名"
                    onClick={() => {
                      setDraftName(detail.name)
                      setRenaming(true)
                    }}
                  >
                    <Pencil className="size-3" />
                  </Button>
                )}
              </>
            )}
            {detail && (
              <Badge
                variant={
                  detail.stage === "ready"
                    ? "secondary"
                    : detail.stage === "failed"
                      ? "destructive"
                      : "outline"
                }
              >
                {STAGE_LABELS[detail.stage] ?? detail.stage}
              </Badge>
            )}
          </div>
          {detail && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-muted-foreground">
              <span>ID: {detail.id.slice(0, 12)}</span>
              <span>方法: {METHOD_LABELS[detail.method] ?? detail.method}</span>
              <span className="tabular-nums">预算: {detail.budget} 帧</span>
              {detail.prune && <span>剪枝: 开启</span>}
              {assignedNode && <span>节点: {assignedNode.name}</span>}
              <span>提交: {formatTimestamp(detail.created)}</span>
            </div>
          )}
        </DialogHeader>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          {loading && !detail ? (
            <div className="flex h-60 items-center justify-center gap-2 text-xs text-muted-foreground">
              <LoaderCircle className="size-4 animate-spin" />
              正在加载场景数据…
            </div>
          ) : detail ? (
            <div className="space-y-4">
              {error && (
                <div
                  role="alert"
                  className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
                >
                  {error}
                </div>
              )}

              {detail.error && (
                <div className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
                  <strong>失败/异常说明：</strong>
                  {detail.error}
                </div>
              )}

              {/* Quick Action Bar */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  {isRunning && (
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={busy}
                      onClick={() => {
                        if (!confirm(`停止重建「${detail.name}」？`)) return
                        void runAction(async () => {
                          await api.json(`scenes/${detail.id}/cancel`, "POST")
                        })
                      }}
                    >
                      <Square className="size-3" />
                      停止重建
                    </Button>
                  )}
                  {(detail.stage === "failed" || detail.stage === "canceled") && (
                    <Button
                      size="xs"
                      variant="secondary"
                      disabled={busy}
                      onClick={() =>
                        void runAction(async () => {
                          await api.json(`scenes/${detail.id}/retry`, "POST")
                        })
                      }
                    >
                      <RotateCw className="size-3" />
                      重新排队
                    </Button>
                  )}
                  {!isRunning && (
                    <Button
                      size="xs"
                      variant="ghost"
                      className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                      disabled={busy}
                      onClick={() => {
                        if (!confirm(`永久删除场景「${detail.name}」及其所有产物？`)) return
                        setBusy(true)
                        setError("")
                        void api
                          .json(`scenes/${detail.id}`, "DELETE")
                          .then(() => {
                            onChanged()
                            onClose()
                          })
                          .catch((e) =>
                            setError(e instanceof Error ? e.message : "删除失败")
                          )
                          .finally(() => setBusy(false))
                      }}
                    >
                      <Trash2 className="size-3" />
                      删除场景
                    </Button>
                  )}
                </div>

                {isReady && (
                  <div className="flex items-center gap-2">
                    <Globe className="size-3.5 text-muted-foreground" />
                    <span className="text-xs text-muted-foreground">公开链接</span>
                    <Switch
                      checked={Boolean(detail.published)}
                      disabled={busy}
                      onCheckedChange={(checked) =>
                        void runAction(async () => {
                          await api.json(
                            `scenes/${detail.id}/sharing?enabled=${checked}`,
                            "PUT"
                          )
                        })
                      }
                    />
                    {shareUrl && (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          void copyToClipboard(shareUrl).then((ok) => {
                            if (!ok) return
                            setCopiedShare(true)
                            setTimeout(() => setCopiedShare(false), 1800)
                          })
                        }}
                      >
                        {copiedShare ? <Check className="size-3" /> : <Copy className="size-3" />}
                        {copiedShare ? "已复制" : "复制"}
                      </Button>
                    )}
                  </div>
                )}
              </div>

              <Tabs value={tab} onValueChange={setTab}>
                <TabsList>
                  <TabsTrigger value="overview">
                    <History className="size-3.5" />
                    概览与时间线
                  </TabsTrigger>
                  <TabsTrigger value="live">
                    <Eye className="size-3.5" />
                    实时预览
                    {preview && (
                      <span className="ml-1 rounded bg-background px-1 font-mono text-[10px]">
                        r{preview.rev}
                      </span>
                    )}
                  </TabsTrigger>
                  <TabsTrigger value="viewer" disabled={!isReady}>
                    <Box className="size-3.5" />
                    3D 产物查看
                  </TabsTrigger>
                  <TabsTrigger value="metrics" disabled={!metrics}>
                    <BarChart3 className="size-3.5" />
                    重建指标
                  </TabsTrigger>
                </TabsList>

                {/* Tab 1: Overview & Timeline */}
                <TabsContent value="overview" className="space-y-4">
                  <div className="rounded-lg border p-4 space-y-3">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium">流水线进度</span>
                      <span className="font-mono text-muted-foreground tabular-nums">
                        {stagePercent(detail.stage)}%
                      </span>
                    </div>
                    <Progress
                      value={stagePercent(detail.stage)}
                      indicatorClassName={
                        detail.stage === "failed"
                          ? "bg-destructive"
                          : detail.stage === "ready"
                            ? "bg-emerald-500"
                            : "bg-blue-500"
                      }
                    />
                    <div className="grid grid-cols-3 gap-2 pt-1 sm:grid-cols-6">
                      {PIPELINE_STAGES.map((st, idx) => {
                        const curIdx = (PIPELINE_STAGES as readonly string[]).indexOf(detail.stage)
                        const done = isReady || (curIdx >= 0 && idx < curIdx)
                        const current = detail.stage === st
                        return (
                          <div
                            key={st}
                            className={`rounded border px-2 py-1.5 text-center text-[11px] ${
                              done
                                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                : current
                                  ? "border-blue-500/40 bg-blue-500/10 font-medium text-blue-700 dark:text-blue-300"
                                  : "text-muted-foreground"
                            }`}
                          >
                            {STAGE_LABELS[st]}
                          </div>
                        )
                      })}
                    </div>
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="rounded-lg border p-4 space-y-2.5">
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                        状态变更记录
                      </h3>
                      {detail.history.length > 0 ? (
                        <ol className="space-y-2 text-xs">
                          {detail.history.map((h, i) => (
                            <li key={i} className="flex items-center justify-between gap-2">
                              <span className="font-medium">
                                {STAGE_LABELS[h.stage] ?? h.stage}
                              </span>
                              <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                                {formatTimestamp(h.at)}
                              </span>
                            </li>
                          ))}
                        </ol>
                      ) : (
                        <p className="text-xs text-muted-foreground">暂无阶段切换记录。</p>
                      )}
                    </div>

                    <div className="rounded-lg border p-4 space-y-2.5">
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                        场景封面
                      </h3>
                      {coverUrl ? (
                        <img
                          src={coverUrl}
                          alt={detail.name}
                          className="h-44 w-full rounded-md border object-cover"
                        />
                      ) : (
                        <div className="flex h-44 flex-col items-center justify-center gap-1.5 rounded-md border border-dashed text-xs text-muted-foreground">
                          <ImageIcon className="size-5" />
                          <span>{isReady ? "封面加载中…" : "重建完成后生成封面"}</span>
                        </div>
                      )}
                    </div>
                  </div>

                  {isReady && detail.assets.length > 0 && (
                    <div className="rounded-lg border p-4 space-y-3">
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                        产物文件下载
                      </h3>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {detail.assets.map((a) => {
                          const meta = ASSET_LABELS[a.name]
                          return (
                            <div
                              key={a.name}
                              className="flex items-center justify-between gap-2 rounded-md border bg-muted/20 px-3 py-2"
                            >
                              <div className="min-w-0">
                                <p className="truncate text-xs font-medium">
                                  {meta?.label ?? a.name}
                                </p>
                                <p className="font-mono text-[11px] text-muted-foreground tabular-nums">
                                  {a.name} · {formatBytes(a.bytes)}
                                </p>
                              </div>
                              <Button
                                size="xs"
                                variant="outline"
                                onClick={() => void downloadAsset(a.name)}
                              >
                                <Download className="size-3" />
                                下载
                              </Button>
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  )}
                </TabsContent>

                {/* Tab 2: Live Preview */}
                <TabsContent value="live" className="space-y-4">
                  {preview?.points ? (
                    <LivePreviewCanvas preview={preview} />
                  ) : (
                    <div className="flex h-52 flex-col items-center justify-center gap-2 rounded-lg border border-dashed text-xs text-muted-foreground">
                      <Eye className="size-5" />
                      <p>
                        {isRunning
                          ? "等待算力节点发布稀疏点云与训练快照（每 3 秒自动刷新）…"
                          : "当前尝试没有可用的实时预览数据。"}
                      </p>
                    </div>
                  )}

                  {viewsUrl && (
                    <div className="rounded-lg border p-3 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium">
                          入选关键帧拼版（<code className="font-mono text-[11px]">views.jpg</code>）
                        </span>
                        <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                          {preview?.views ?? "—"} 帧
                          {preview?.candidates ? ` / 候选 ${preview.candidates} 帧` : ""}
                        </span>
                      </div>
                      <img
                        src={viewsUrl}
                        alt="Selected views contact sheet"
                        className="max-h-72 w-full rounded border bg-black object-contain"
                      />
                    </div>
                  )}
                </TabsContent>

                {/* Tab 3: Finished 3D Artifact Viewer */}
                <TabsContent value="viewer" className="space-y-3">
                  {isReady && (
                    <ArtifactViewer
                      api={api}
                      sceneId={detail.id}
                      variant={viewerVariant}
                      onVariantChange={setViewerVariant}
                    />
                  )}
                </TabsContent>

                {/* Tab 4: Metrics */}
                <TabsContent value="metrics" className="space-y-4">
                  {metrics && (
                    <>
                      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                        <div className="rounded-lg border p-3">
                          <div className="text-[11px] text-muted-foreground">相机配准</div>
                          <div className="mt-1 font-mono text-lg font-semibold tabular-nums">
                            {metrics.registered ?? "—"}
                            {metrics.selected ? ` / ${metrics.selected}` : ""}
                          </div>
                        </div>
                        <div className="rounded-lg border p-3">
                          <div className="text-[11px] text-muted-foreground">重投影误差</div>
                          <div className="mt-1 font-mono text-lg font-semibold tabular-nums">
                            {typeof metrics.reprojection_error_px === "number"
                              ? `${metrics.reprojection_error_px.toFixed(2)} px`
                              : "—"}
                          </div>
                        </div>
                        <div className="rounded-lg border p-3">
                          <div className="text-[11px] text-muted-foreground">
                            {typeof metrics.splats === "number" ? "Gaussian 数量" : "PLY / SOG 大小"}
                          </div>
                          <div className="mt-1 font-mono text-lg font-semibold tabular-nums">
                            {typeof metrics.splats === "number"
                              ? metrics.splats.toLocaleString()
                              : typeof metrics.sog_bytes === "number"
                                ? formatBytes(metrics.sog_bytes)
                                : "—"}
                          </div>
                        </div>
                        <div className="rounded-lg border p-3">
                          <div className="text-[11px] text-muted-foreground">训练步数 / 训练器</div>
                          <div className="mt-1 font-mono text-lg font-semibold tabular-nums">
                            {metrics.steps ?? "—"}
                            <span className="ml-1 text-xs font-normal text-muted-foreground">
                              {metrics.trainer ?? ""}
                            </span>
                          </div>
                        </div>
                      </div>

                      {sectors && (
                        <div className="rounded-lg border p-4 space-y-2.5">
                          <div className="flex items-center justify-between text-xs">
                            <span className="font-medium">相机八扇区环绕分布</span>
                            <span className="text-[11px] text-muted-foreground">
                              每 45° 一扇区，检查是否存在明显盲区
                            </span>
                          </div>
                          <div className="grid grid-cols-8 items-end gap-2 pt-2 h-28">
                            {sectors.map((count, i) => (
                              <div key={i} className="flex h-full flex-col items-center justify-end gap-1">
                                <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
                                  {count}
                                </span>
                                <div
                                  className={`w-full rounded-t ${
                                    count === 0 ? "bg-destructive/30" : "bg-primary/80"
                                  }`}
                                  style={{ height: `${Math.max(6, (count / maxSector) * 76)}%` }}
                                />
                                <span className="font-mono text-[10px] text-muted-foreground">
                                  S{i + 1}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {metrics.elapsed && (
                        <div className="rounded-lg border p-4 space-y-2">
                          <h3 className="text-xs font-medium">各阶段累计时间点</h3>
                          <Separator />
                          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5 pt-1">
                            {Object.entries(metrics.elapsed).map(([k, v]) => (
                              <div key={k} className="rounded bg-muted/40 px-2.5 py-2 text-xs">
                                <div className="text-[11px] text-muted-foreground">
                                  {k === "complete" ? "总耗时" : STAGE_LABELS[k] ?? k}
                                </div>
                                <div className="font-mono font-semibold tabular-nums">
                                  {formatSeconds(v)}
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </TabsContent>
              </Tabs>
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}
