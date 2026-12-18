import { useEffect, useRef, useState } from "react"
import { AlertCircle, LoaderCircle, Maximize2 } from "lucide-react"
import type { AdminApi } from "@/api"
import { Button } from "@/components/ui/button"

export function ArtifactViewer({
  api,
  sceneId,
  variant,
  onVariantChange,
}: {
  api: AdminApi
  sceneId: string
  variant: "viewer.html" | "lite.html"
  onVariantChange: (v: "viewer.html" | "lite.html") => void
}) {
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const [blobUrl, setBlobUrl] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")

  useEffect(() => {
    const controller = new AbortController()
    let created: string | null = null
    setBlobUrl(null)
    setLoading(true)
    setError("")
    api
      .blob(`scenes/${sceneId}/assets/${variant}`, controller.signal)
      .then((blob) => {
        if (controller.signal.aborted) return
        const htmlBlob = new Blob([blob], { type: "text/html;charset=utf-8" })
        created = URL.createObjectURL(htmlBlob)
        setBlobUrl(created)
        setLoading(false)
      })
      .catch((e) => {
        if (controller.signal.aborted) return
        setError(e instanceof Error ? e.message : "查看器加载失败")
        setLoading(false)
      })
    return () => {
      controller.abort()
      if (created) URL.revokeObjectURL(created)
    }
  }, [api, sceneId, variant])

  const ready = !loading && !error && Boolean(blobUrl)

  return (
    <div className="flex flex-col overflow-hidden rounded-lg border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/40 px-3 py-2">
        <div className="inline-flex rounded-md border bg-background p-0.5 text-xs">
          {(
            [
              ["viewer.html", "高清完整版"],
              ["lite.html", "流畅减量版"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => onVariantChange(id)}
              className={`rounded-sm px-2.5 py-1 text-xs font-medium transition-colors ${
                variant === id
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {ready && (
          <Button
            type="button"
            variant="outline"
            size="xs"
            onClick={() => void iframeRef.current?.requestFullscreen?.().catch(() => {})}
          >
            <Maximize2 className="size-3" />
            全屏查看
          </Button>
        )}
      </div>

      <div className="relative h-[460px] w-full bg-zinc-950">
        {loading && (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-zinc-400">
            <LoaderCircle className="size-4 animate-spin" />
            正在加载独立 3D 查看器…
          </div>
        )}
        {!loading && error && (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center text-xs text-destructive">
            <AlertCircle className="size-5" />
            <p>{error}</p>
          </div>
        )}
        {ready && blobUrl && (
          <iframe
            ref={iframeRef}
            key={blobUrl}
            src={blobUrl}
            title="MobileGS 3D Viewer"
            allowFullScreen
            sandbox="allow-scripts allow-downloads"
            className="h-full w-full border-0"
          />
        )}
      </div>
    </div>
  )
}
