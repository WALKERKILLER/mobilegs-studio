import { useState } from "react"
import {
  Eye,
  Globe,
  Layers3,
  Plus,
  RotateCw,
  Search,
  Square,
  Trash2,
} from "lucide-react"
import type { NodeRecord, SceneSummary } from "@/api"
import {
  formatTimestamp,
  isRunningStage,
  METHOD_LABELS,
  PIPELINE_STAGES,
  STAGE_LABELS,
  stagePercent,
} from "@/lib/format"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/primitives"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

type Filter = "all" | "running" | "ready" | "failed"

export function ScenesPage({
  scenes,
  nodes,
  busy,
  onNewScene,
  onInspect,
  onCancel,
  onRetry,
  onDelete,
}: {
  scenes: SceneSummary[]
  nodes: NodeRecord[]
  busy: boolean
  onNewScene: () => void
  onInspect: (sceneId: string) => void
  onCancel: (scene: SceneSummary) => void
  onRetry: (scene: SceneSummary) => void
  onDelete: (scene: SceneSummary) => void
}) {
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState<Filter>("all")

  const nodeName = new Map(nodes.map((n) => [n.id, n.name]))

  const filtered = scenes.filter((s) => {
    if (filter === "running" && !isRunningStage(s.stage)) return false
    if (filter === "ready" && s.stage !== "ready") return false
    if (filter === "failed" && s.stage !== "failed" && s.stage !== "canceled") return false
    const q = query.trim().toLowerCase()
    if (!q) return true
    return (
      s.name.toLowerCase().includes(q) ||
      s.id.toLowerCase().includes(q) ||
      (STAGE_LABELS[s.stage] ?? s.stage).toLowerCase().includes(q)
    )
  })

  const counts = {
    all: scenes.length,
    running: scenes.filter((s) => isRunningStage(s.stage)).length,
    ready: scenes.filter((s) => s.stage === "ready").length,
    failed: scenes.filter((s) => s.stage === "failed" || s.stage === "canceled").length,
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input
              placeholder="搜索场景名称或 ID…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="pl-8 text-xs"
            />
          </div>
          <div className="inline-flex rounded-md border bg-muted/40 p-0.5 text-xs">
            {(
              [
                ["all", "全部"],
                ["running", "进行中"],
                ["ready", "已完成"],
                ["failed", "失败/已停"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setFilter(id)}
                className={`rounded-sm px-2.5 py-1 text-xs font-medium transition-colors ${
                  filter === id
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {label}
                <span className="ml-1 font-mono text-[10px] opacity-70 tabular-nums">
                  {counts[id]}
                </span>
              </button>
            ))}
          </div>
        </div>

        <Button size="sm" onClick={onNewScene}>
          <Plus className="size-3.5" />
          新建重建任务
        </Button>
      </div>

      <Card className="py-0 overflow-hidden">
        <CardContent className="p-0">
          {filtered.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow className="bg-muted/40">
                  <TableHead>场景</TableHead>
                  <TableHead>阶段与进度</TableHead>
                  <TableHead>策略 / 预算</TableHead>
                  <TableHead>算力节点</TableHead>
                  <TableHead>提交时间</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((s) => {
                  const moving = isRunningStage(s.stage)
                  const stepIdx = (PIPELINE_STAGES as readonly string[]).indexOf(s.stage)
                  return (
                    <TableRow
                      key={s.id}
                      className="cursor-pointer"
                      onClick={() => onInspect(s.id)}
                    >
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-foreground">{s.name}</span>
                          {s.published && (
                            <Badge variant="outline" className="text-[10px]">
                              <Globe className="size-2.5" />
                              公开
                            </Badge>
                          )}
                          {s.preview ? (
                            <Badge variant="secondary" className="font-mono text-[10px]">
                              实时 r{s.preview}
                            </Badge>
                          ) : null}
                        </div>
                        <div className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                          {s.id.slice(0, 12)}
                        </div>
                      </TableCell>

                      <TableCell className="min-w-[190px]">
                        <div className="space-y-1.5">
                          <div className="flex items-center gap-1.5 text-xs">
                            <span
                              className={`size-2 rounded-full ${
                                s.stage === "ready"
                                  ? "bg-emerald-500"
                                  : s.stage === "failed"
                                    ? "bg-destructive"
                                    : moving
                                      ? "bg-blue-500 animate-pulse"
                                      : "bg-muted-foreground/50"
                              }`}
                            />
                            <span className="font-medium">
                              {STAGE_LABELS[s.stage] ?? s.stage}
                            </span>
                            {moving && (
                              <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                                {stepIdx + 1}/{PIPELINE_STAGES.length}
                              </span>
                            )}
                          </div>
                          {moving && (
                            <Progress
                              value={stagePercent(s.stage)}
                              className="h-1"
                              indicatorClassName="bg-blue-500"
                            />
                          )}
                          {s.error && (
                            <p className="max-w-xs truncate text-[11px] text-destructive" title={s.error}>
                              {s.error}
                            </p>
                          )}
                        </div>
                      </TableCell>

                      <TableCell>
                        <div className="text-xs">{METHOD_LABELS[s.method] ?? s.method}</div>
                        <div className="font-mono text-[11px] text-muted-foreground tabular-nums">
                          {s.budget} 帧{s.prune ? " · 剪枝" : ""}
                        </div>
                      </TableCell>

                      <TableCell>
                        <span className="text-xs text-muted-foreground">
                          {s.node ? nodeName.get(s.node) ?? s.node.slice(0, 8) : "—"}
                        </span>
                      </TableCell>

                      <TableCell className="font-mono text-xs text-muted-foreground tabular-nums">
                        {formatTimestamp(s.created)}
                      </TableCell>

                      <TableCell
                        className="text-right"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="inline-flex items-center justify-end gap-1">
                          <Button
                            size="xs"
                            variant="outline"
                            onClick={() => onInspect(s.id)}
                          >
                            <Eye className="size-3" />
                            {s.stage === "ready" ? "查看产物" : moving ? "看进度" : "详情"}
                          </Button>
                          {moving && (
                            <Button
                              size="xs"
                              variant="ghost"
                              disabled={busy}
                              onClick={() => onCancel(s)}
                            >
                              <Square className="size-3" />
                              停止
                            </Button>
                          )}
                          {(s.stage === "failed" || s.stage === "canceled") && (
                            <Button
                              size="xs"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => onRetry(s)}
                            >
                              <RotateCw className="size-3" />
                              重试
                            </Button>
                          )}
                          {!moving && (
                            <Button
                              size="icon-xs"
                              variant="ghost"
                              className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                              aria-label={`删除「${s.name}」`}
                              disabled={busy}
                              onClick={() => onDelete(s)}
                            >
                              <Trash2 className="size-3.5" />
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          ) : (
            <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
              <div className="flex size-10 items-center justify-center rounded-lg border bg-muted">
                <Layers3 className="size-5 text-muted-foreground" />
              </div>
              <p className="text-sm font-medium">
                {scenes.length === 0 ? "还没有重建任务" : "当前筛选下没有场景"}
              </p>
              <p className="max-w-sm text-xs text-muted-foreground">
                既可以从手机 App 引导拍摄提交，也可以直接点击右上角从 Web 上传视频或照片开始重建。
              </p>
              {scenes.length === 0 && (
                <Button size="sm" className="mt-2" onClick={onNewScene}>
                  <Plus className="size-3.5" />
                  新建重建任务
                </Button>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
