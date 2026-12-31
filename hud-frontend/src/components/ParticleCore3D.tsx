"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import type { HudState } from "@/lib/labels";
import type { FrequencyBands } from "@/hooks/useAudioAnalyzer";

export interface ParticleCore3DProps {
  state: HudState;
  getFrequencyBands: () => FrequencyBands;
  onGpuRenderer?: (rendererName: string) => void;
}

const PARTICLE_COUNT = 6000;
const BASE_RADIUS = 1.65;
/** Leaves room for the instrument ring and captions around the sphere. */
const CORE_SCALE = 0.63;
const CAMERA_DISTANCE = 5.2;
const DUST_COUNT = 700;
const COMET_ORBITS = 3;
const COMET_POINTS = 46;

const VERTEX_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uAudioBass;
  uniform float uAudioMid;
  uniform float uAudioHigh;
  uniform float uTurbulence;
  uniform float uSwirl;
  uniform float uPulse;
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

    // A band of light climbs the sphere once each time JARVIS changes state
    float band = uPulse > 0.0 ? smoothstep(0.26, 0.0, abs(dir.y - (1.25 - uPulse * 2.5))) : 0.0;

    float radialOffset = bassPulse + midDisp + fineRipple + band * 0.16;
    vec3 displaced = position + dir * radialOffset;

    // Twist the sphere around its axis while he is thinking
    float twist = uSwirl * dir.y * (1.1 + 0.4 * sin(uTime * 1.3));
    float c = cos(twist);
    float s = sin(twist);
    displaced.xz = mat2(c, -s, s, c) * displaced.xz;

    vEnergy = clamp(abs(radialOffset) * 1.7 + uAudioMid * 0.8 + uAudioBass * 0.6 + band, 0.0, 1.0);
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

/** Soft sun at the centre of the sphere, so it has depth instead of reading as a hollow shell. */
const NUCLEUS_FRAGMENT = /* glsl */ `
  uniform vec3 uPrimaryColor;
  uniform vec3 uSecondaryColor;
  uniform float uGlow;
  varying vec2 vUv;

  void main() {
    float d = length(vUv - vec2(0.5)) * 2.0;
    if (d > 1.0) discard;
    float heart = exp(-d * d * 26.0);
    float aura = exp(-d * 4.2) * (1.0 - d);
    vec3 color = mix(uSecondaryColor, uPrimaryColor, aura + heart) + vec3(0.55) * heart;
    gl_FragColor = vec4(color, (heart * 0.75 + aura * 0.5) * uGlow);
  }
`;

const NUCLEUS_VERTEX = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

/** Comets that run around the core on tilted orbits, each with a fading tail. */
const COMET_VERTEX = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  attribute float aOrbit;
  attribute float aTail;
  varying float vFade;

  void main() {
    float angle = uSpeed * (1.0 + aOrbit * 0.22) + aOrbit * 2.4 - aTail * 0.95;
    float radius = 2.02 + aOrbit * 0.15;
    vec3 p = vec3(cos(angle) * radius, 0.0, sin(angle) * radius);
    float tilt = 0.45 + aOrbit * 1.05;
    float roll = aOrbit * 1.7;
    p = vec3(p.x, p.y * cos(tilt) - p.z * sin(tilt), p.y * sin(tilt) + p.z * cos(tilt));
    p = vec3(p.x * cos(roll) - p.y * sin(roll), p.x * sin(roll) + p.y * cos(roll), p.z);
    vFade = 1.0 - aTail;
    vec4 mv = modelViewMatrix * vec4(p, 1.0);
    gl_Position = projectionMatrix * mv;
    gl_PointSize = mix(3.0, 15.0, vFade * vFade) * (4.5 / max(1.0, -mv.z));
  }
`;

const COMET_FRAGMENT = /* glsl */ `
  uniform vec3 uPrimaryColor;
  varying float vFade;

  void main() {
    float d = length(gl_PointCoord - vec2(0.5));
    if (d > 0.5) discard;
    float glow = exp(-d * 7.0);
    gl_FragColor = vec4(uPrimaryColor + vec3(0.5) * vFade * glow, glow * vFade * vFade * 0.9);
  }
`;

interface StateVisualProfile {
  primary: string;
  secondary: string;
  turbulence: number;
  rotSpeed: number;
  swirl: number;
}

const STATE_PROFILES: Record<HudState, StateVisualProfile> = {
  IDLE: {
    primary: "#00f0ff",
    secondary: "#0066cc",
    turbulence: 0.06,
    rotSpeed: 0.16,
    swirl: 0,
  },
  LISTENING: {
    primary: "#0077ff",
    secondary: "#00f0ff",
    turbulence: 0.14,
    rotSpeed: 0.34,
    swirl: 0,
  },
  THINKING: {
    primary: "#ffaa00",
    secondary: "#ff5500",
    turbulence: 0.26,
    rotSpeed: 0.95,
    swirl: 0.85,
  },
  EXECUTING_TOOL: {
    primary: "#00ff88",
    secondary: "#00f0ff",
    turbulence: 0.22,
    rotSpeed: 0.65,
    swirl: 0.4,
  },
  PRE_EXECUTION_CONFIRM: {
    primary: "#ff3344",
    secondary: "#ffaa00",
    turbulence: 0.32,
    rotSpeed: 0.8,
    swirl: 0.2,
  },
  SPEAKING: {
    primary: "#00f0ff",
    secondary: "#ffcc33",
    turbulence: 0.16,
    rotSpeed: 0.28,
    swirl: 0,
  },
  OFFLINE: {
    primary: "#5b7085",
    secondary: "#26384a",
    turbulence: 0.03,
    rotSpeed: 0.05,
    swirl: 0,
  },
};

/**
 * Pure Three.js GLSL audio-reactive 6,000-point Fibonacci particle sphere, glowing nucleus,
 * orbital rings, comets and drifting dust.
 * Avoids React reconciler internal hooks so Next.js 15 App Router + static export run at 60 FPS cleanly.
 */
export function ParticleCore3D({
  state,
  getFrequencyBands,
  onGpuRenderer,
}: ParticleCore3DProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<HudState>(state);
  const [webglFailed, setWebglFailed] = useState(false);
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
    // Step back in tall, narrow windows so the core keeps fitting inside the instrument ring
    const fitCamera = (w: number, h: number) => {
      camera.position.z = CAMERA_DISTANCE * Math.max(1, (0.64 * h) / (0.94 * w));
    };
    fitCamera(width, height);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        alpha: true,
        antialias: true,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglFailed(true);
      return;
    }
    const calmMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0.15 : 1;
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
      uSwirl: { value: 0 },
      uPulse: { value: 0 },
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
    const core = new THREE.Group();
    core.scale.setScalar(CORE_SCALE);
    scene.add(core);
    core.add(points);

    // Glowing nucleus
    const nucleusGeo = new THREE.PlaneGeometry(3.1, 3.1);
    const nucleusUniforms = {
      uPrimaryColor: uniforms.uPrimaryColor,
      uSecondaryColor: uniforms.uSecondaryColor,
      uGlow: { value: 0.55 },
    };
    const nucleusMat = new THREE.ShaderMaterial({
      vertexShader: NUCLEUS_VERTEX,
      fragmentShader: NUCLEUS_FRAGMENT,
      uniforms: nucleusUniforms,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const nucleus = new THREE.Mesh(nucleusGeo, nucleusMat);
    core.add(nucleus);

    // Comets
    const cometTotal = COMET_ORBITS * COMET_POINTS;
    const orbits = new Float32Array(cometTotal);
    const tails = new Float32Array(cometTotal);
    for (let i = 0; i < cometTotal; i++) {
      orbits[i] = Math.floor(i / COMET_POINTS);
      tails[i] = (i % COMET_POINTS) / COMET_POINTS;
    }
    const cometGeo = new THREE.BufferGeometry();
    cometGeo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(cometTotal * 3), 3));
    cometGeo.setAttribute("aOrbit", new THREE.BufferAttribute(orbits, 1));
    cometGeo.setAttribute("aTail", new THREE.BufferAttribute(tails, 1));
    const cometUniforms = {
      uTime: uniforms.uTime,
      uSpeed: { value: 0 },
      uPrimaryColor: uniforms.uPrimaryColor,
    };
    const cometMat = new THREE.ShaderMaterial({
      vertexShader: COMET_VERTEX,
      fragmentShader: COMET_FRAGMENT,
      uniforms: cometUniforms,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const comets = new THREE.Points(cometGeo, cometMat);
    comets.frustumCulled = false; // positions are computed in the shader
    core.add(comets);

    // Drifting dust gives the empty space around the core some depth
    const dustPositions = new Float32Array(DUST_COUNT * 3);
    for (let i = 0; i < DUST_COUNT; i++) {
      const h1 = ((i * 16807 + 11) % 2147483647) / 2147483647;
      const theta = goldenAngle * i;
      const y = 1 - (i / (DUST_COUNT - 1)) * 2;
      const flat = Math.sqrt(Math.max(0, 1 - y * y));
      const radius = 2.6 + ((h1 * 9973) % 1) * 3.4;
      dustPositions[i * 3] = Math.cos(theta) * flat * radius * 1.35;
      dustPositions[i * 3 + 1] = y * radius;
      dustPositions[i * 3 + 2] = -0.8 - Math.abs(Math.sin(theta) * flat * radius); // always behind the core
    }
    const dustGeo = new THREE.BufferGeometry();
    dustGeo.setAttribute("position", new THREE.BufferAttribute(dustPositions, 3));
    const dustMat = new THREE.PointsMaterial({
      color: new THREE.Color("#7fdcff"),
      size: 0.018,
      transparent: true,
      opacity: 0.5,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const dust = new THREE.Points(dustGeo, dustMat);
    scene.add(dust);

    // Orbital telemetry rings
    const outerGeo = new THREE.TorusGeometry(2.32, 0.009, 12, 128);
    const outerMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color("#00f0ff"),
      transparent: true,
      opacity: 0.35,
      blending: THREE.AdditiveBlending,
    });
    const ringOuter = new THREE.Mesh(outerGeo, outerMat);
    core.add(ringOuter);

    const innerGeo = new THREE.TorusGeometry(2.02, 0.007, 12, 96);
    const innerMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color("#0077ff"),
      transparent: true,
      opacity: 0.25,
      blending: THREE.AdditiveBlending,
    });
    const ringInner = new THREE.Mesh(innerGeo, innerMat);
    core.add(ringInner);

    const targetPrimary = new THREE.Color("#00f0ff");
    const targetSecondary = new THREE.Color("#0066cc");

    let rafId = 0;
    let lastTime = performance.now();
    let shownState = stateRef.current;

    const animate = (now: number) => {
      const dt = Math.min((now - lastTime) / 1000, 0.1) * calmMotion;
      lastTime = now;

      const profile = STATE_PROFILES[stateRef.current] || STATE_PROFILES.IDLE;
      const bands = bandsFnRef.current();

      if (stateRef.current !== shownState) {
        shownState = stateRef.current;
        uniforms.uPulse.value = 0.001;
      }
      if (uniforms.uPulse.value > 0) {
        const next = uniforms.uPulse.value + dt * 1.25;
        uniforms.uPulse.value = next >= 1 ? 0 : next;
      }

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
      uniforms.uSwirl.value = THREE.MathUtils.lerp(uniforms.uSwirl.value, profile.swirl, 0.05);
      nucleusUniforms.uGlow.value =
        0.5 + uniforms.uAudioBass.value * 0.7 + 0.07 * Math.sin(uniforms.uTime.value * 1.6);
      nucleus.scale.setScalar(1 + uniforms.uAudioMid.value * 0.5);
      cometUniforms.uSpeed.value += dt * (0.55 + profile.rotSpeed * 1.6);
      dust.rotation.y += dt * 0.018;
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
      fitCamera(w, h);
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    const observer = new ResizeObserver(handleResize);
    observer.observe(container);

    return () => {
      window.cancelAnimationFrame(rafId);
      observer.disconnect();
      geometry.dispose();
      particleMaterial.dispose();
      outerGeo.dispose();
      outerMat.dispose();
      innerGeo.dispose();
      innerMat.dispose();
      nucleusGeo.dispose();
      nucleusMat.dispose();
      cometGeo.dispose();
      cometMat.dispose();
      dustGeo.dispose();
      dustMat.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
    };
  }, []);

  if (webglFailed) {
    // No GPU access: keep a glowing core on screen rather than an empty hole
    return (
      <div className="flex h-full w-full items-center justify-center">
        <div
          className="h-[34vh] w-[34vh] rounded-full"
          style={{
            background:
              "radial-gradient(circle, #fff 0%, var(--accent) 12%, color-mix(in srgb, var(--accent) 35%, transparent) 38%, transparent 70%)",
          }}
        />
      </div>
    );
  }

  return <div ref={containerRef} className="relative h-full w-full" />;
}
