"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import type { AssistantState } from "@/hooks/useJarvisSocket";
import type { FrequencyBands } from "@/hooks/useAudioAnalyzer";

export interface ParticleCore3DProps {
  state: AssistantState;
  getFrequencyBands: () => FrequencyBands;
  onGpuRenderer?: (rendererName: string) => void;
}

const PARTICLE_COUNT = 6000;
const BASE_RADIUS = 1.65;

const VERTEX_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uAudioBass;
  uniform float uAudioMid;
  uniform float uAudioHigh;
  uniform float uTurbulence;
  attribute float aPhase;
  attribute float aRandom;
  varying float vEnergy;
  varying float vRand;

  float harmonicWave(vec3 p, float t, float phase) {
    float w1 = sin(p.x * 3.4 + t * 2.1 + phase);
    float w2 = cos(p.y * 3.9 - t * 1.8 + phase * 0.7);
    float w3 = sin(p.z * 4.2 + t * 2.5 - phase * 1.3);
    return (w1 + w2 + w3) / 3.0;
  }

  void main() {
    vec3 dir = normalize(position);
    float wave = harmonicWave(dir, uTime, aPhase);
    float fineRipple = sin(dir.y * 14.0 + uTime * 5.0 + aPhase) * uAudioHigh * 0.18;
    float bassPulse = uAudioBass * 0.44 * (0.6 + 0.4 * sin(aPhase + uTime * 6.0));
    float midDisp = wave * (uTurbulence + uAudioMid * 0.58);

    float radialOffset = bassPulse + midDisp + fineRipple;
    vec3 displaced = position + dir * radialOffset;

    vEnergy = clamp(abs(radialOffset) * 1.7 + uAudioMid * 0.8 + uAudioBass * 0.6, 0.0, 1.0);
    vRand = aRandom;

    vec4 mvPosition = modelViewMatrix * vec4(displaced, 1.0);
    gl_Position = projectionMatrix * mvPosition;

    float baseSize = mix(10.0, 22.0, aRandom) + (uAudioBass * 16.0 + uAudioMid * 12.0);
    gl_PointSize = baseSize * (4.5 / max(1.0, -mvPosition.z));
  }
`;

const FRAGMENT_SHADER = /* glsl */ `
  uniform vec3 uPrimaryColor;
  uniform vec3 uSecondaryColor;
  varying float vEnergy;
  varying float vRand;

  void main() {
    vec2 uv = gl_PointCoord - vec2(0.5);
    float dist = length(uv);
    if (dist > 0.5) discard;

    // Sharp glowing core + smooth bloom-like outer halo (preserves full alpha transparency)
    float core = 1.0 - smoothstep(0.0, 0.24, dist);
    float halo = exp(-dist * 7.5);
    vec3 color = mix(uPrimaryColor, uSecondaryColor, clamp(vEnergy + vRand * 0.28, 0.0, 1.0));
    color += vec3(0.45) * core;

    float alpha = clamp(core * 0.9 + halo * 0.55, 0.0, 1.0);
    gl_FragColor = vec4(color, alpha);
  }
`;

interface StateVisualProfile {
  primary: string;
  secondary: string;
  turbulence: number;
  rotSpeed: number;
}

const STATE_PROFILES: Record<AssistantState, StateVisualProfile> = {
  IDLE: {
    primary: "#00f0ff",
    secondary: "#0066cc",
    turbulence: 0.06,
    rotSpeed: 0.16,
  },
  LISTENING: {
    primary: "#0077ff",
    secondary: "#00f0ff",
    turbulence: 0.14,
    rotSpeed: 0.34,
  },
  THINKING: {
    primary: "#ffaa00",
    secondary: "#ff5500",
    turbulence: 0.26,
    rotSpeed: 0.95,
  },
  EXECUTING_TOOL: {
    primary: "#00ff88",
    secondary: "#00f0ff",
    turbulence: 0.22,
    rotSpeed: 0.65,
  },
  PRE_EXECUTION_CONFIRM: {
    primary: "#ff3344",
    secondary: "#ffaa00",
    turbulence: 0.32,
    rotSpeed: 0.8,
  },
  SPEAKING: {
    primary: "#00f0ff",
    secondary: "#ffcc33",
    turbulence: 0.16,
    rotSpeed: 0.28,
  },
};

/**
 * Pure Three.js GLSL audio-reactive 6,000-point Fibonacci particle sphere & orbital rings.
 * Avoids React reconciler internal hooks so Next.js 15 App Router + static export run at 60 FPS cleanly.
 */
export function ParticleCore3D({
  state,
  getFrequencyBands,
  onGpuRenderer,
}: ParticleCore3DProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<AssistantState>(state);
  const bandsFnRef = useRef<() => FrequencyBands>(getFrequencyBands);
  const gpuCbRef = useRef(onGpuRenderer);

  stateRef.current = state;
  bandsFnRef.current = getFrequencyBands;
  gpuCbRef.current = onGpuRenderer;

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const width = Math.max(1, container.clientWidth);
    const height = Math.max(1, container.clientHeight);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, width / height, 0.1, 100);
    camera.position.set(0, 0, 5.2);

    const renderer = new THREE.WebGLRenderer({
      alpha: true,
      antialias: true,
      powerPreference: "high-performance",
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(width, height);
    renderer.setClearColor(0x000000, 0);
    container.appendChild(renderer.domElement);

    try {
      const gl = renderer.getContext();
      const dbg = gl.getExtension("WEBGL_debug_renderer_info");
      if (dbg) {
        const rawRenderer = String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || "");
        if (rawRenderer && gpuCbRef.current) {
          gpuCbRef.current(rawRenderer);
        }
      }
    } catch {
      // Ignore WebGL debug extension errors
    }

    // 6,000-point Fibonacci Sphere BufferGeometry
    const positions = new Float32Array(PARTICLE_COUNT * 3);
    const phases = new Float32Array(PARTICLE_COUNT);
    const randoms = new Float32Array(PARTICLE_COUNT);
    const goldenAngle = Math.PI * (3 - Math.sqrt(5));

    for (let i = 0; i < PARTICLE_COUNT; i++) {
      const y = 1 - (i / (PARTICLE_COUNT - 1)) * 2;
      const radiusAtY = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = goldenAngle * i;

      positions[i * 3] = Math.cos(theta) * radiusAtY * BASE_RADIUS;
      positions[i * 3 + 1] = y * BASE_RADIUS;
      positions[i * 3 + 2] = Math.sin(theta) * radiusAtY * BASE_RADIUS;

      phases[i] = (i % 628) * 0.01;
      randoms[i] = ((i * 16807) % 2147483647) / 2147483647;
    }

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute("aPhase", new THREE.BufferAttribute(phases, 1));
    geometry.setAttribute("aRandom", new THREE.BufferAttribute(randoms, 1));

    const uniforms = {
      uTime: { value: 0 },
      uAudioBass: { value: 0 },
      uAudioMid: { value: 0 },
      uAudioHigh: { value: 0 },
      uTurbulence: { value: 0.06 },
      uPrimaryColor: { value: new THREE.Color("#00f0ff") },
      uSecondaryColor: { value: new THREE.Color("#0066cc") },
    };

    const particleMaterial = new THREE.ShaderMaterial({
      vertexShader: VERTEX_SHADER,
      fragmentShader: FRAGMENT_SHADER,
      uniforms,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const points = new THREE.Points(geometry, particleMaterial);
    scene.add(points);

    // Orbital telemetry rings
    const outerGeo = new THREE.TorusGeometry(2.32, 0.009, 12, 128);
    const outerMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color("#00f0ff"),
      transparent: true,
      opacity: 0.35,
      blending: THREE.AdditiveBlending,
    });
    const ringOuter = new THREE.Mesh(outerGeo, outerMat);
    scene.add(ringOuter);

    const innerGeo = new THREE.TorusGeometry(2.02, 0.007, 12, 96);
    const innerMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color("#0077ff"),
      transparent: true,
      opacity: 0.25,
      blending: THREE.AdditiveBlending,
    });
    const ringInner = new THREE.Mesh(innerGeo, innerMat);
    scene.add(ringInner);

    const targetPrimary = new THREE.Color("#00f0ff");
    const targetSecondary = new THREE.Color("#0066cc");

    let rafId = 0;
    let lastTime = performance.now();

    const animate = (now: number) => {
      const dt = Math.min((now - lastTime) / 1000, 0.1);
      lastTime = now;

      const profile = STATE_PROFILES[stateRef.current] || STATE_PROFILES.IDLE;
      const bands = bandsFnRef.current();

      targetPrimary.set(profile.primary);
      targetSecondary.set(profile.secondary);

      uniforms.uTime.value += dt * (1.0 + bands.vocalMidEnergy * 0.8);
      uniforms.uAudioBass.value = THREE.MathUtils.lerp(
        uniforms.uAudioBass.value,
        bands.subBassEnergy,
        0.24
      );
      uniforms.uAudioMid.value = THREE.MathUtils.lerp(
        uniforms.uAudioMid.value,
        bands.vocalMidEnergy,
        0.24
      );
      uniforms.uAudioHigh.value = THREE.MathUtils.lerp(
        uniforms.uAudioHigh.value,
        bands.highFreqEnergy,
        0.24
      );
      uniforms.uTurbulence.value = THREE.MathUtils.lerp(
        uniforms.uTurbulence.value,
        profile.turbulence,
        0.08
      );
      uniforms.uPrimaryColor.value.lerp(targetPrimary, 0.08);
      uniforms.uSecondaryColor.value.lerp(targetSecondary, 0.08);

      points.rotation.y += dt * profile.rotSpeed;
      points.rotation.x = Math.sin(uniforms.uTime.value * 0.35) * 0.14;

      ringOuter.rotation.z += dt * profile.rotSpeed * 0.55;
      ringOuter.rotation.x = Math.PI * 0.38 + Math.sin(uniforms.uTime.value * 0.4) * 0.08;
      const sOuter = 1.0 + uniforms.uAudioBass.value * 0.12;
      ringOuter.scale.set(sOuter, sOuter, sOuter);

      ringInner.rotation.y -= dt * profile.rotSpeed * 0.85;
      ringInner.rotation.z = Math.PI * 0.22;
      const sInner = 1.0 + uniforms.uAudioMid.value * 0.15;
      ringInner.scale.set(sInner, sInner, sInner);

      outerMat.color.lerp(targetPrimary, 0.08);
      innerMat.color.lerp(targetSecondary, 0.08);

      renderer.render(scene, camera);
      rafId = window.requestAnimationFrame(animate);
    };

    rafId = window.requestAnimationFrame(animate);

    const handleResize = () => {
      if (!container) return;
      const w = Math.max(1, container.clientWidth);
      const h = Math.max(1, container.clientHeight);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    window.addEventListener("resize", handleResize);

    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener("resize", handleResize);
      geometry.dispose();
      particleMaterial.dispose();
      outerGeo.dispose();
      outerMat.dispose();
      innerGeo.dispose();
      innerMat.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
    };
  }, []);

  return <div ref={containerRef} className="relative w-full h-full" />;
}
