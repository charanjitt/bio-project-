import { useEffect, useRef } from 'react'
import * as THREE from 'three'

function createGlowSprite() {
  const canvas = document.createElement('canvas')
  canvas.width = 64
  canvas.height = 64
  const ctx = canvas.getContext('2d')
  if (!ctx) return null

  const grad = ctx.createRadialGradient(32, 32, 0, 32, 32, 32)
  grad.addColorStop(0, 'rgba(255,255,255,1)')
  grad.addColorStop(0.28, 'rgba(255,255,255,0.85)')
  grad.addColorStop(0.65, 'rgba(255,255,255,0.2)')
  grad.addColorStop(1, 'rgba(255,255,255,0)')
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, 64, 64)

  const tex = new THREE.CanvasTexture(canvas)
  tex.needsUpdate = true
  return tex
}

function buildSculptureGeometry() {
  const count = 9500
  const positions = new Float32Array(count * 3)
  const colors = new Float32Array(count * 3)

  const goldBright = new THREE.Color('#fef3c7')
  const amber = new THREE.Color('#f59e0b')
  const iceBright = new THREE.Color('#e0f2fe')
  const iceBlue = new THREE.Color('#38bdf8')
  const temp = new THREE.Color()

  for (let i = 0; i < count; i++) {
    let x = 0
    let y = 0
    let z = 0
    const zone = i / count

    if (zone < 0.56) {
      // Outer vitamin capsule shell (superellipsoid / rounded capsule)
      const u = Math.random() * Math.PI * 2
      const v = Math.acos(2 * Math.random() - 1)
      const sinV = Math.sin(v)
      const rJitter = 0.94 + Math.random() * 0.14
      const radius = 1.38 * rJitter
      x = radius * sinV * Math.cos(u)
      y = radius * 1.95 * Math.cos(v)
      z = radius * sinV * Math.sin(u)

      // Taper slightly at ends for sleek aerodynamic bio-capsule silhouette
      const taper = 1.0 - 0.12 * Math.abs(Math.cos(v))
      x *= taper
      z *= taper

      if (y >= 0.05) {
        temp.copy(amber).lerp(goldBright, Math.random() * 0.72)
      } else {
        temp.copy(iceBlue).lerp(iceBright, Math.random() * 0.65)
      }
    } else if (zone < 0.78) {
      // Bright dense inner core sphere (mirrors the glowing inner lens/porthole)
      const u = Math.random() * Math.PI * 2
      const v = Math.acos(2 * Math.random() - 1)
      const r = 0.56 * Math.cbrt(Math.random()) + 0.18
      x = r * Math.sin(v) * Math.cos(u)
      y = 0.62 + r * Math.cos(v)
      z = r * Math.sin(v) * Math.sin(u) + 0.35
      temp.copy(goldBright).lerp(iceBright, Math.random() * 0.45)
    } else {
      // Swept orbital molecular fins / helix strands
      const arm = i % 3
      const t = Math.random()
      const angle = t * Math.PI * 3.4 + (arm * Math.PI * 2) / 3
      const rad = 1.45 + t * 0.75 + (Math.random() - 0.5) * 0.16
      x = Math.cos(angle) * rad
      y = -1.9 + t * 3.2 + (Math.random() - 0.5) * 0.18
      z = Math.sin(angle) * rad
      temp.copy(t > 0.55 ? amber : iceBlue).lerp(iceBright, Math.random() * 0.35)
    }

    positions[i * 3] = x
    positions[i * 3 + 1] = y
    positions[i * 3 + 2] = z

    colors[i * 3] = temp.r
    colors[i * 3 + 1] = temp.g
    colors[i * 3 + 2] = temp.b
  }

  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3))
  return geo
}

function buildStarfieldGeometry() {
  const count = 1300
  const positions = new Float32Array(count * 3)
  const colors = new Float32Array(count * 3)

  const white = new THREE.Color('#ffffff')
  const warm = new THREE.Color('#fde68a')
  const cool = new THREE.Color('#7dd3fc')

  for (let i = 0; i < count; i++) {
    positions[i * 3] = (Math.random() - 0.5) * 26
    positions[i * 3 + 1] = (Math.random() - 0.5) * 16
    positions[i * 3 + 2] = (Math.random() - 0.5) * 14 - 3

    const pick = Math.random()
    const col = pick < 0.5 ? white : pick < 0.78 ? warm : cool
    colors[i * 3] = col.r
    colors[i * 3 + 1] = col.g
    colors[i * 3 + 2] = col.b
  }

  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3))
  return geo
}

export default function ParticleScene() {
  const containerRef = useRef(null)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return undefined

    let renderer
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: 'high-performance',
      })
    } catch {
      return undefined
    }

    const width = container.clientWidth || window.innerWidth
    const height = container.clientHeight || window.innerHeight

    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setSize(width, height)
    container.appendChild(renderer.domElement)

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 100)
    camera.position.set(0, 0, 8.2)

    const sprite = createGlowSprite()

    const sculptureGeo = buildSculptureGeometry()
    const sculptureMat = new THREE.PointsMaterial({
      size: 0.068,
      map: sprite,
      vertexColors: true,
      transparent: true,
      opacity: 0.92,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    })
    const sculpture = new THREE.Points(sculptureGeo, sculptureMat)
    // Positioned right-of-center & angled diagonally, matching reference composition
    sculpture.position.set(width >= 900 ? 1.85 : 0.2, 0.1, 0)
    sculpture.rotation.z = -0.62
    sculpture.rotation.x = 0.28
    scene.add(sculpture)

    const starsGeo = buildStarfieldGeometry()
    const starsMat = new THREE.PointsMaterial({
      size: 0.045,
      map: sprite,
      vertexColors: true,
      transparent: true,
      opacity: 0.62,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    })
    const stars = new THREE.Points(starsGeo, starsMat)
    scene.add(stars)

    let targetX = 0
    let targetY = 0
    function onPointerMove(e) {
      const nx = (e.clientX / window.innerWidth) * 2 - 1
      const ny = (e.clientY / window.innerHeight) * 2 - 1
      targetX = nx * 0.28
      targetY = ny * 0.18
    }
    window.addEventListener('pointermove', onPointerMove, { passive: true })

    function handleResize() {
      if (!container) return
      const w = container.clientWidth || window.innerWidth
      const h = container.clientHeight || window.innerHeight
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      renderer.setSize(w, h)
      sculpture.position.x = w >= 900 ? 1.85 : 0.2
    }
    window.addEventListener('resize', handleResize)

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    let frameId = 0
    const clock = new THREE.Clock()

    function renderLoop() {
      const t = clock.getElapsedTime()
      if (!reducedMotion) {
        sculpture.rotation.y = t * 0.22 + targetX
        sculpture.rotation.x = 0.28 + targetY + Math.sin(t * 0.6) * 0.04
        sculpture.position.y = 0.1 + Math.sin(t * 0.9) * 0.12
        stars.rotation.y = t * 0.018
        stars.rotation.x = targetY * 0.12
      }
      renderer.render(scene, camera)
      if (!reducedMotion) {
        frameId = window.requestAnimationFrame(renderLoop)
      }
    }
    renderLoop()

    return () => {
      window.cancelAnimationFrame(frameId)
      window.removeEventListener('pointermove', onPointerMove)
      window.removeEventListener('resize', handleResize)
      sculptureGeo.dispose()
      sculptureMat.dispose()
      starsGeo.dispose()
      starsMat.dispose()
      if (sprite) sprite.dispose()
      renderer.dispose()
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement)
      }
    }
  }, [])

  return <div ref={containerRef} className="hero__canvas-wrap" aria-hidden="true" />
}
