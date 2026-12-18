import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Cpu,
  Eye,
  Layers3,
  Plus,
} from "lucide-react"
import type { NodeRecord, ProbeResult, SceneSummary } from "@/api"
import {
  formatTimestamp,
  isRunningStage,
  STAGE_LABELS,
  stagePercent,
} from "@/lib/format"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Progress } from "@/components/ui/primitives"

export function OverviewPage({
  nodes,
  scenes,
  probes,
  onNavigate,
  onAddNode,
  onNewScene,
  onInspectScene,
}: {
  nodes: NodeRecord[]
  scenes: SceneSummary[]
  probes: Record<string, ProbeResult>
  onNavigate: (tab: "nodes" | "scenes" | "guide") => void
  onAddNode: () => void
  onNewScene: () => void
  onInspectScene: (sceneId: string) => void
}) {
  const enabledNodes = nodes.filter((n) => n.enabled)
  const runningScenes = scenes.filter((s) => isRunningStage(s.stage))
  const readyScenes = scenes.filter((s) => s.stage === "ready")
  const failedScenes = scenes.filter((s) => s.stage === "failed")
  const nodeName = new Map(nodes.map((n) => [n.id, n.name]))

  const kpis = [
    {
      label: "可调度算力节点",
      value: `${enabledNodes.length} / ${nodes.length}`,
      hint: `${nodes.filter((n) => n.transport === "ssh").length} 个 SSH 托管`,
      icon: Cpu,
    },
    {
      label: "排队与重建中",
      value: String(runningScenes.length),
      hint: runningScenes.length > 0 ? "调度器每 2 秒同步进度" : "当前集群空闲",
      icon: Activity,
    },
    {
      label: "已完成 3D 场景",
      value: String(readyScenes.length),
      hint: `${scenes.filter((s) => s.published).length} 个已开启公开链接`,
      icon: CheckCircle2,
    },
    {
      label: "异常 / 失败任务",
      value: String(failedScenes.length),
      hint: failedScenes.length > 0 ? "建议检查节点显存或输入重叠" : "无异常告警",
      icon: AlertTriangle,
      warn: failedScenes.length > 0,
    },
  ]

  return (
    <div className="space-y-6">
      {/* KPI strip */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {kpis.map((k) => {
          const Icon = k.icon
          return (
            <Card key={k.label} className="gap-2 py-4">
              <CardHeader className="flex flex-row items-center justify-between px-4 pb-0">
                <CardDescription className="text-xs font-medium">{k.label}</CardDescription>
                <Icon
                  className={`size-4 ${k.warn ? "text-destructive" : "text-muted-foreground"}`}
                />
              </CardHeader>
              <CardContent className="px-4">
                <div className="font-mono text-2xl font-semibold tracking-tight tabular-nums">
                  {k.value}
                </div>
                <p className="mt-1 text-[11px] text-muted-foreground">{k.hint}</p>
              </CardContent>
            </Card>
          )
        })}
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Running + Recent Scenes */}
        <div className="space-y-4 lg:col-span-7">
          <Card className="gap-4 py-4">
            <CardHeader className="flex flex-row items-center justify-between px-4">
              <div>
                <CardTitle className="text-sm">实时重建队列</CardTitle>
                <CardDescription className="text-xs">
                  正在执行的 3DGS 任务可点击实时查看稀疏点云与训练快照
                </CardDescription>
              </div>
              <Button size="xs" onClick={onNewScene}>
                <Plus className="size-3" />
                新建任务
              </Button>
            </CardHeader>
            <CardContent className="px-4">
              {runningScenes.length > 0 ? (
                <div className="space-y-3">
                  {runningScenes.map((s) => (
                    <div
                      key={s.id}
                      className="rounded-lg border bg-muted/20 p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="truncate text-sm font-semibold">{s.name}</span>
                            <Badge variant="outline" className="text-[10px]">
                              {STAGE_LABELS[s.stage] ?? s.stage}
                            </Badge>
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                            {s.node ? `节点: ${nodeName.get(s.node) ?? s.node.slice(0, 8)}` : "等待分配节点"}
                            {s.preview ? ` · 预览 rev ${s.preview}` : ""}
                          </div>
                        </div>
                        <Button
                          size="xs"
                          variant="secondary"
                          onClick={() => onInspectScene(s.id)}
                        >
                          <Eye className="size-3" />
                          实时预览
                        </Button>
                      </div>
                      <Progress
                        value={stagePercent(s.stage)}
                        className="h-1.5"
                        indicatorClassName="bg-blue-500"
                      />
                    </div>
                  ))}
                </div>
              ) : (
                <div className="flex flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed py-10 text-center text-xs text-muted-foreground">
                  <Layers3 className="size-5" />
                  <p>当前没有进行中的重建任务</p>
                </div>
              )}
            </CardContent>
          </Card>

          <Card className="gap-3 py-4">
            <CardHeader className="flex flex-row items-center justify-between px-4">
              <div>
                <CardTitle className="text-sm">近期场景产物</CardTitle>
                <CardDescription className="text-xs">点击任意场景打开 3D 查看器与重建指标</CardDescription>
              </div>
              <Button
                size="xs"
                variant="ghost"
                onClick={() => onNavigate("scenes")}
              >
                全部任务
                <ArrowUpRight className="size-3" />
              </Button>
            </CardHeader>
            <CardContent className="px-4">
              {scenes.length > 0 ? (
                <div className="divide-y rounded-lg border">
                  {scenes.slice(0, 6).map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      onClick={() => onInspectScene(s.id)}
                      className="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left transition-colors hover:bg-muted/40"
                    >
                      <div className="min-w-0">
                        <div className="truncate text-xs font-medium">{s.name}</div>
                        <div className="font-mono text-[11px] text-muted-foreground tabular-nums">
                          {formatTimestamp(s.created)} · {s.budget} 帧
                        </div>
                      </div>
                      <Badge
                        variant={
                          s.stage === "ready"
                            ? "secondary"
                            : s.stage === "failed"
                              ? "destructive"
                              : "outline"
                        }
                        className="text-[10px]"
                      >
                        {STAGE_LABELS[s.stage] ?? s.stage}
                      </Badge>
                    </button>
                  ))}
                </div>
              ) : (
                <p className="py-6 text-center text-xs text-muted-foreground">暂无历史场景。</p>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Right: Compute Cluster Snapshot */}
        <div className="lg:col-span-5">
          <Card className="gap-3 py-4">
            <CardHeader className="flex flex-row items-center justify-between px-4">
              <div>
                <CardTitle className="text-sm">算力集群状态</CardTitle>
                <CardDescription className="text-xs">各 GPU 节点在线状态与负载概览</CardDescription>
              </div>
              <div className="flex items-center gap-1">
                <Button size="xs" variant="outline" onClick={onAddNode}>
                  <Plus className="size-3" />
                  接入
                </Button>
                <Button size="xs" variant="ghost" onClick={() => onNavigate("nodes")}>
                  管理
                  <ArrowUpRight className="size-3" />
                </Button>
              </div>
            </CardHeader>
            <CardContent className="px-4">
              {nodes.length > 0 ? (
                <div className="space-y-2.5">
                  {nodes.map((n) => {
                    const p = probes[n.id]
                    const gpu = p?.gpu
                    return (
                      <div key={n.id} className="rounded-lg border p-3 space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className={`size-2 shrink-0 rounded-full ${
                                p?.state === "ok"
                                  ? "bg-emerald-500"
                                  : p?.state === "fail"
                                    ? "bg-destructive"
                                    : n.tunnel_active
                                      ? "bg-emerald-500/60"
                                      : "bg-muted-foreground/40"
                              }`}
                            />
                            <span className="truncate text-xs font-semibold">{n.name}</span>
                          </div>
                          <Badge variant={n.enabled ? "secondary" : "outline"} className="text-[10px]">
                            {n.active_scene ? "计算中" : n.enabled ? "空闲" : "已暂停"}
                          </Badge>
                        </div>
                        <div className="font-mono text-[11px] text-muted-foreground truncate">
                          {gpu ? gpu.name : n.origin}
                        </div>
                        {gpu?.memory_total_mb && gpu.memory_used_mb !== undefined && (
                          <div className="space-y-0.5 pt-0.5">
                            <Progress
                              value={Math.round((gpu.memory_used_mb / gpu.memory_total_mb) * 100)}
                              className="h-1"
                            />
                            <div className="flex justify-between font-mono text-[10px] text-muted-foreground tabular-nums">
                              <span>
                                VRAM {(gpu.memory_used_mb / 1024).toFixed(1)} /{" "}
                                {(gpu.memory_total_mb / 1024).toFixed(1)} GiB
                              </span>
                              {gpu.utilization !== undefined && <span>{gpu.utilization}%</span>}
                            </div>
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed py-10 text-center text-xs text-muted-foreground">
                  <Cpu className="size-5" />
                  <p>尚未接入任何 GPU 算力节点</p>
                  <Button size="xs" onClick={onAddNode}>
                    接入算力节点
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
