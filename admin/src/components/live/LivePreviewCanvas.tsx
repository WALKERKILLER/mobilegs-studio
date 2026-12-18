import { useEffect, useMemo, useRef, useState } from "react"
import { Camera, RotateCcw, Sparkles } from "lucide-react"
import type { PreviewData } from "@/api"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"

type DecodedCloud = {
  count: number
  xyz: Float32Array
  rgb: Uint8Array
  size: Float32Array
  alpha: Float32Array
}

function decodePoints(b64?: string): DecodedCloud {
  if (!b64) {
    return {
      count: 0,
      xyz: new Float32Array(0),
      rgb: new Uint8Array(0),
      size: new Float32Array(0),
      alpha: new Float32Array(0),
    }
  }
  const binary = atob(b64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  const view = new DataView(bytes.buffer)
  const stride = 11
  const count = Math.floor(bytes.length / stride)
  const xyz = new Float32Array(count * 3)
  const rgb = new Uint8Array(count * 3)
  const size = new Float32Array(count)
  const alpha = new Float32Array(count)
  for (let i = 0; i < count; i++) {
    const o = i * stride
    xyz[i * 3] = (view.getInt16(o, true) / 32767) * 4
    xyz[i * 3 + 1] = (view.getInt16(o + 2, true) / 32767) * 4
    xyz[i * 3 + 2] = (view.getInt16(o + 4, true) / 32767) * 4
    rgb[i * 3] = bytes[o + 6]
    rgb[i * 3 + 1] = bytes[o + 7]
    rgb[i * 3 + 2] = bytes[o + 8]
    const footprint = bytes[o + 9] / 400
    size[i] = footprint * footprint
    alpha[i] = bytes[o + 10] / 255
  }
  return { count, xyz, rgb, size, alpha }
}

export function LivePreviewCanvas({ preview }: { preview: PreviewData }) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [yaw, setYaw] = useState(0.55)
  const [pitch, setPitch] = useState(0.32)
  const [zoom, setZoom] = useState(1.0)
  const [showCameras, setShowCameras] = useState(true)
  const [sizeTick, setSizeTick] = useState(0)
  const dragRef = useRef<{ x: number; y: number; yaw: number; pitch: number } | null>(null)

  const cloud = useMemo(() => decodePoints(preview.points), [preview.points])
  const cameras = preview.cameras ?? []

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      setZoom((z) => Math.max(0.4, Math.min(3.5, z * (e.deltaY > 0 ? 0.92 : 1.08))))
    }
    canvas.addEventListener("wheel", onWheel, { passive: false })
    const ro = new ResizeObserver(() => setSizeTick((t) => t + 1))
    ro.observe(canvas)
    return () => {
      canvas.removeEventListener("wheel", onWheel)
      ro.disconnect()
    }
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext("2d")
    if (!ctx) return

    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    const rect = canvas.getBoundingClientRect()
    const w = Math.max(1, Math.round(rect.width))
    const h = Math.max(1, Math.round(rect.height))
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr
      canvas.height = h * dpr
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    // Neutral dark viewport for high point-cloud legibility
    ctx.fillStyle = "#0b0d11"
    ctx.fillRect(0, 0, w, h)

    const cy = Math.cos(yaw)
    const sy = Math.sin(yaw)
    const cp = Math.cos(pitch)
    const sp = Math.sin(pitch)
    const dist = 3.6 / zoom
    const focal = Math.min(w, h) * 0.95

    const project = (x: number, y: number, z: number): [number, number, number] | null => {
      const rx = cy * x + sy * z
      const rz0 = -sy * x + cy * z
      const ry = cp * y - sp * rz0
      const rz = sp * y + cp * rz0 + dist
      if (rz <= 0.15) return null
      return [w / 2 + (rx / rz) * focal, h / 2 - (ry / rz) * focal, rz]
    }

    // Subtle ground reference grid at y = -0.6
    ctx.strokeStyle = "rgba(255,255,255,0.06)"
    ctx.lineWidth = 1
    for (let g = -2; g <= 2; g += 0.5) {
      const a = project(g, -0.6, -2)
      const b = project(g, -0.6, 2)
      if (a && b) {
        ctx.beginPath()
        ctx.moveTo(a[0], a[1])
        ctx.lineTo(b[0], b[1])
        ctx.stroke()
      }
      const c = project(-2, -0.6, g)
      const d = project(2, -0.6, g)
      if (c && d) {
        ctx.beginPath()
        ctx.moveTo(c[0], c[1])
        ctx.lineTo(d[0], d[1])
        ctx.stroke()
      }
    }

    // Painter's sort points back-to-front
    const order: { i: number; sx: number; sy: number; z: number }[] = []
    for (let i = 0; i < cloud.count; i++) {
      const p = project(cloud.xyz[i * 3], cloud.xyz[i * 3 + 1], cloud.xyz[i * 3 + 2])
      if (!p) continue
      if (p[0] < -20 || p[0] > w + 20 || p[1] < -20 || p[1] > h + 20) continue
      order.push({ i, sx: p[0], sy: p[1], z: p[2] })
    }
    order.sort((a, b) => b.z - a.z)

    const isSplats = preview.kind === "splats"
    for (const item of order) {
      const idx = item.i
      const r = cloud.rgb[idx * 3]
      const g = cloud.rgb[idx * 3 + 1]
      const b = cloud.rgb[idx * 3 + 2]
      const a = isSplats ? Math.max(0.25, cloud.alpha[idx] * 0.9) : 0.92
      const radius = isSplats
        ? Math.max(1.4, Math.min(11, (cloud.size[idx] * focal * 2.2) / item.z))
        : Math.max(1.3, Math.min(3.5, 4.2 / item.z))
      ctx.fillStyle = `rgba(${r},${g},${b},${a.toFixed(2)})`
      ctx.beginPath()
      ctx.arc(item.sx, item.sy, radius, 0, Math.PI * 2)
      ctx.fill()
    }

    // Draw solved camera frustums
    if (showCameras && cameras.length > 0) {
      ctx.strokeStyle = "rgba(96, 165, 250, 0.75)"
      ctx.fillStyle = "rgba(147, 197, 253, 0.95)"
      ctx.lineWidth = 1.2
      for (const cam of cameras) {
        if (cam.length < 10) continue
        const [, cx, cy0, cz, fx, fy, fz, ux, uy, uz] = cam
        // right = forward x up
        const rx = fy * uz - fz * uy
        const ry = fz * ux - fx * uz
        const rz = fx * uy - fy * ux
        const tip = project(cx, cy0, cz)
        if (!tip) continue
        const s = 0.08
        const f = 0.14
        const corners = [
          project(cx + fx * f + rx * s + ux * s * 0.7, cy0 + fy * f + ry * s + uy * s * 0.7, cz + fz * f + rz * s + uz * s * 0.7),
          project(cx + fx * f - rx * s + ux * s * 0.7, cy0 + fy * f - ry * s + uy * s * 0.7, cz + fz * f - rz * s + uz * s * 0.7),
          project(cx + fx * f - rx * s - ux * s * 0.7, cy0 + fy * f - ry * s - uy * s * 0.7, cz + fz * f - rz * s - uz * s * 0.7),
          project(cx + fx * f + rx * s - ux * s * 0.7, cy0 + fy * f + ry * s - uy * s * 0.7, cz + fz * f + rz * s - uz * s * 0.7),
        ]
        ctx.beginPath()
        ctx.arc(tip[0], tip[1], 2.2, 0, Math.PI * 2)
        ctx.fill()
        if (corners.every(Boolean)) {
          const pts = corners as [number, number, number][]
          ctx.beginPath()
          for (let k = 0; k < 4; k++) {
            ctx.moveTo(tip[0], tip[1])
            ctx.lineTo(pts[k][0], pts[k][1])
            const next = pts[(k + 1) % 4]
            ctx.lineTo(next[0], next[1])
          }
          ctx.stroke()
        }
      }
    }
  }, [cloud, cameras, yaw, pitch, zoom, showCameras, preview.kind, sizeTick])

  return (
    <div className="relative overflow-hidden rounded-lg border bg-[#0b0d11]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-black/40 px-3 py-2 text-xs text-zinc-200">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary" className="bg-white/10 text-zinc-100 hover:bg-white/15">
            <Sparkles className="size-3" />
            {preview.kind === "splats" ? "训练快照 (Splats)" : "稀疏点云 (SfM)"}
          </Badge>
          <span className="font-mono text-[11px] text-zinc-400 tabular-nums">
            rev {preview.rev} · {cloud.count.toLocaleString()} 点
            {cameras.length > 0 ? ` · ${cameras.length} 相机` : ""}
            {preview.step !== undefined && preview.steps
              ? ` · Step ${preview.step}/${preview.steps}`
              : ""}
          </span>
        </div>
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="text-zinc-300 hover:bg-white/10 hover:text-white"
            onClick={() => setShowCameras((v) => !v)}
          >
            <Camera className="size-3" />
            {showCameras ? "隐藏相机" : "显示相机"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="text-zinc-300 hover:bg-white/10 hover:text-white"
            onClick={() => {
              setYaw(0.55)
              setPitch(0.32)
              setZoom(1.0)
            }}
          >
            <RotateCcw className="size-3" />
            复位
          </Button>
        </div>
      </div>

      <canvas
        ref={canvasRef}
        className="h-[340px] w-full cursor-grab active:cursor-grabbing select-none"
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId)
          dragRef.current = { x: e.clientX, y: e.clientY, yaw, pitch }
        }}
        onPointerMove={(e) => {
          if (!dragRef.current) return
          const dx = e.clientX - dragRef.current.x
          const dy = e.clientY - dragRef.current.y
          setYaw(dragRef.current.yaw + dx * 0.008)
          setPitch(Math.max(-1.35, Math.min(1.35, dragRef.current.pitch + dy * 0.008)))
        }}
        onPointerUp={() => {
          dragRef.current = null
        }}
        onPointerCancel={() => {
          dragRef.current = null
        }}
      />
      <div className="pointer-events-none absolute right-2.5 bottom-2 rounded bg-black/55 px-2 py-0.5 text-[11px] text-zinc-400">
        左键拖拽旋转 · 滚轮缩放
      </div>
    </div>
  )
}
