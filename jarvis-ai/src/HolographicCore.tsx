import { useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, MutableRefObject } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import type { AIState } from './types';

type Palette = { primary: string; secondary: string; accent: string; threat: number };
const palettes: Record<AIState, Palette> = {
  IDLE: { primary: '#19f0ff', secondary: '#1450ff', accent: '#77f7ff', threat: .18 },
  LISTENING: { primary: '#48e8ff', secondary: '#168dff', accent: '#c5fbff', threat: .3 },
  THINKING: { primary: '#b254ff', secondary: '#4020db', accent: '#f0c9ff', threat: .6 },
  EXECUTING: { primary: '#ffbf69', secondary: '#126ce8', accent: '#ffdd9d', threat: .7 },
  SUCCESS: { primary: '#6fffb0', secondary: '#159b72', accent: '#d8ffe8', threat: .2 },
  ERROR: { primary: '#ff557f', secondary: '#c32652', accent: '#ffb0b9', threat: 1 },
};
const color = (value: string) => new THREE.Color(value);

const shellVertex = `varying vec3 vNormal; varying vec3 vWorld; void main(){vNormal=normalize(normalMatrix*normal); vec4 w=modelMatrix*vec4(position,1.0); vWorld=w.xyz; gl_Position=projectionMatrix*viewMatrix*w;}`;
const shellFragment = `uniform float uTime; uniform vec3 uPrimary; uniform vec3 uSecondary; uniform vec3 uAccent; varying vec3 vNormal; varying vec3 vWorld;
void main(){ float fres=pow(1.0-max(dot(normalize(vNormal),vec3(0.,0.,1.)),0.),2.2); float scan=sin(vWorld.y*70.-uTime*5.)*.5+.5; float band=smoothstep(.92,1.,fract(vWorld.y*.6-uTime*.35)); float line=smoothstep(.52,.98,scan)*.14; vec3 c=mix(uSecondary,uPrimary,fres); c*=fres*1.35+line+band*.75; c+=uAccent*pow(fres,3.)*.32; gl_FragColor=vec4(c, .72); }`;
const particleVertex = `attribute float aRadius; attribute float aAngle; attribute float aPhase; attribute float aSpeed; uniform float uTime; varying float vAlpha; void main(){float a=aAngle+uTime*aSpeed*.35/(aRadius+.6); float h=fract(aPhase+uTime*aSpeed*.025); float wob=sin(uTime*.6+aAngle*7.)*.12; vec3 p=vec3(cos(a)*(aRadius+wob),h*5.5-.3,sin(a)*(aRadius+wob)); vec4 mv=modelViewMatrix*vec4(p,1.); gl_PointSize=(1.4+aPhase*3.2)*(70./max(-mv.z,1.)); vAlpha=(.3+aPhase*.7)*smoothstep(0.,.15,h)*(1.-smoothstep(.75,1.,h)); gl_Position=projectionMatrix*mv;}`;
const particleFragment = `uniform vec3 uColor; varying float vAlpha; void main(){float d=distance(gl_PointCoord,vec2(.5))*2.; if(d>1.) discard; float glow=exp(-d*d*3.)*(1.-smoothstep(.8,1.,d)); gl_FragColor=vec4(uColor,glow*vAlpha);}`;
const beamVertex = `varying vec2 vUv; void main(){vUv=uv; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`;
const beamFragment = `uniform float uTime; uniform vec3 uColor; varying vec2 vUv; void main(){float streak=sin(vUv.x*110.+uTime*1.6)*.5+.5; float rise=fract(vUv.y*3.-uTime*.6); float fade=pow(vUv.y,1.6)*(1.-smoothstep(.88,1.,vUv.y)); float a=fade*(streak*.5+.5)*(rise*.4+.6)*.12; gl_FragColor=vec4(uColor,a);}`;
const gridVertex = `varying vec3 vWorld; void main(){vec4 w=modelMatrix*vec4(position,1.);vWorld=w.xyz;gl_Position=projectionMatrix*viewMatrix*w;}`;
const gridFragment = `uniform float uTime; uniform vec3 uPrimary; uniform vec3 uSecondary; varying vec3 vWorld; void main(){vec2 p=vWorld.xz; vec2 cell=abs(fract(p*1.25)-.5); vec2 major=abs(fract(p*.25)-.5); float lines=max(smoothstep(.47,.5,cell.x),smoothstep(.47,.5,cell.y)); float majors=max(smoothstep(.485,.5,major.x),smoothstep(.485,.5,major.y)); float d=length(p); float fade=exp(-d*.16)*(.2+.8*smoothstep(2.9,3.4,d)); float pulse=exp(-abs(fract(d*.08-uTime*.12)-.5)*30.)*.6; vec3 c=uSecondary*(lines*.35+majors*.7)+uPrimary*majors*pulse; gl_FragColor=vec4(c*fade,.8);}`;

function Hologram({ palette, reducedMotion }: { palette: Palette; reducedMotion: boolean }) {
  const shell = useRef<THREE.Mesh>(null); const lattice = useRef<THREE.Mesh>(null); const core = useRef<THREE.Mesh>(null);
  const uniforms = useMemo(() => ({ uTime: { value: 0 }, uPrimary: { value: color(palette.primary) }, uSecondary: { value: color(palette.secondary) }, uAccent: { value: color(palette.accent) } }), [palette]);
  useFrame(({ clock }, delta) => { const t=clock.elapsedTime; uniforms.uTime.value=reducedMotion ? 0 : t; if (reducedMotion) return; if(shell.current) shell.current.rotation.y+=delta*.15; if(lattice.current){lattice.current.rotation.x=t*.07;lattice.current.rotation.y=-t*.11;} if(core.current) core.current.scale.setScalar(1+Math.sin(t*2.4)*.08); });
  return <group position={[0,1.85,0]}>
    <mesh ref={shell} scale={.78}><icosahedronGeometry args={[1,6]} /><shaderMaterial uniforms={uniforms} vertexShader={shellVertex} fragmentShader={shellFragment} transparent depthWrite={false} blending={THREE.AdditiveBlending} /></mesh>
    <mesh ref={lattice} scale={.9}><icosahedronGeometry args={[1,2]} /><meshBasicMaterial color={palette.primary} wireframe transparent opacity={.42} blending={THREE.AdditiveBlending} /></mesh>
    <mesh ref={core} scale={.16}><icosahedronGeometry args={[1,3]} /><meshBasicMaterial color={palette.accent} /></mesh>
  </group>;
}

function OrbitRings({ palette, reducedMotion }: { palette: Palette; reducedMotion: boolean }) {
  const rings = useRef<THREE.Mesh[]>([]);
  const specs = useMemo(() => [
    { radius: 1.15, tilt: [Math.PI / 2, 0, 0], color: palette.primary },
    { radius: 1.35, tilt: [Math.PI / 2.4, .4, 0], color: '#ff2bd6' },
    { radius: 1.6, tilt: [Math.PI / 1.7, -.3, .2], color: palette.primary },
  ], [palette]);
  useFrame(({ clock }) => { if (reducedMotion) return; const t=clock.elapsedTime; rings.current.forEach((ring,i)=>{ring.rotation.z=t*(i%2?-0.22:.16)*(i+1);}); });
  return <>{specs.map((spec, i) => <mesh key={spec.radius} ref={node=>{if(node) rings.current[i]=node;}} rotation={spec.tilt as [number,number,number]} position={[0,1.85,0]}>
    <torusGeometry args={[spec.radius,.009,6,256]} /><meshBasicMaterial color={spec.color} transparent opacity={i===1?.82:.62} blending={THREE.AdditiveBlending} depthWrite={false} />
  </mesh>)}</>;
}

function ParticleField({ palette, state, reducedMotion }: { palette: Palette; state: AIState; reducedMotion: boolean }) {
  const points = useRef<THREE.Points>(null);
  const geometry = useMemo(() => {
    const count = state === 'EXECUTING' ? 640 : 420; const g = new THREE.BufferGeometry();
    const radius = new Float32Array(count), angle = new Float32Array(count), phase = new Float32Array(count), speed = new Float32Array(count);
    let seed=17; const random=()=>{seed=(seed*1664525+1013904223)>>>0;return seed/4294967296;};
    for(let i=0;i<count;i+=1){const column=i%4===0;radius[i]=column ? .15+random()*1.45 : 1.5+Math.pow(random(),.7)*5.5;angle[i]=random()*Math.PI*2;phase[i]=random();speed[i]=(.3+random()*.9)*(column?2.2:1);}
    g.setAttribute('position',new THREE.BufferAttribute(new Float32Array(count*3),3)); g.setAttribute('aRadius',new THREE.BufferAttribute(radius,1)); g.setAttribute('aAngle',new THREE.BufferAttribute(angle,1)); g.setAttribute('aPhase',new THREE.BufferAttribute(phase,1)); g.setAttribute('aSpeed',new THREE.BufferAttribute(speed,1)); return g;
  }, [state]);
  const uniforms=useMemo(()=>({uTime:{value:0},uColor:{value:color(palette.primary)}}),[palette]);
  useFrame(({clock})=>{if(points.current&&!reducedMotion)(points.current.material as THREE.ShaderMaterial).uniforms.uTime.value=clock.elapsedTime;});
  return <points ref={points} geometry={geometry} frustumCulled={false}><shaderMaterial uniforms={uniforms} vertexShader={particleVertex} fragmentShader={particleFragment} transparent depthWrite={false} blending={THREE.AdditiveBlending} /></points>;
}

function BeamAndGrid({ palette, reducedMotion }: { palette: Palette; reducedMotion: boolean }) {
  const beam=useRef<THREE.Group>(null); const grid=useRef<THREE.Mesh>(null);
  const beamUniforms=useMemo(()=>({uTime:{value:0},uColor:{value:color(palette.primary)}}),[palette]);
  const gridUniforms=useMemo(()=>({uTime:{value:0},uPrimary:{value:color(palette.primary)},uSecondary:{value:color(palette.secondary)}}),[palette]);
  useFrame(({clock})=>{if(reducedMotion)return;const t=clock.elapsedTime;beamUniforms.uTime.value=t;gridUniforms.uTime.value=t;if(beam.current)beam.current.rotation.y=t*.025;});
  return <>
    <group ref={beam} position={[0,0,0]}>{[1,.82,.64].map((scale,i)=><mesh key={scale} position={[0,.825,0]} scale={scale}><cylinderGeometry args={[.95,.12,1.65,64,1,true]} /><shaderMaterial uniforms={beamUniforms} vertexShader={beamVertex} fragmentShader={beamFragment} transparent depthWrite={false} blending={THREE.AdditiveBlending} side={THREE.DoubleSide} /></mesh>)}</group>
    <mesh ref={grid} rotation={[-Math.PI/2,0,0]} position={[0,-.02,0]}><planeGeometry args={[80,80]} /><shaderMaterial uniforms={gridUniforms} vertexShader={gridVertex} fragmentShader={gridFragment} transparent depthWrite={false} blending={THREE.AdditiveBlending} /></mesh>
  </>;
}

function Scene({ state, reducedMotion, pointer, onFps }: { state: AIState; reducedMotion: boolean; pointer: MutableRefObject<THREE.Vector2>; onFps: (fps: number) => void }) {
  const group=useRef<THREE.Group>(null); const palette=palettes[state]; const stats=useRef({last:0,frames:0});
  useFrame(({clock})=>{const t=clock.elapsedTime;if(group.current){group.current.rotation.y=THREE.MathUtils.lerp(group.current.rotation.y,pointer.current.x*.12,.04);group.current.rotation.x=THREE.MathUtils.lerp(group.current.rotation.x,pointer.current.y*.08+(reducedMotion?0:Math.sin(t*.3)*.035),.04);}stats.current.frames+=1;if(t-stats.current.last>1){onFps(Math.round(stats.current.frames/Math.max(t-stats.current.last,1)));stats.current={last:t,frames:0};}});
  return <group ref={group}><BeamAndGrid palette={palette} reducedMotion={reducedMotion}/><OrbitRings palette={palette} reducedMotion={reducedMotion}/><Hologram palette={palette} reducedMotion={reducedMotion}/><ParticleField palette={palette} state={state} reducedMotion={reducedMotion}/><pointLight color={palette.primary} intensity={2.4+palette.threat*2} distance={5}/></group>;
}

export default function HolographicCore({ state }: { state: AIState }) {
  const [fallback,setFallback]=useState(false); const [reducedMotion,setReducedMotion]=useState(false); const [fps,setFps]=useState(60);
  const pointer=useRef(new THREE.Vector2()); const canvas=useRef<HTMLCanvasElement|null>(null);
  const lost=useRef((event: Event)=>{event.preventDefault();setFallback(true);});
  useEffect(()=>{const media=window.matchMedia('(prefers-reduced-motion: reduce)');const update=()=>setReducedMotion(media.matches);update();media.addEventListener('change',update);const move=(event:PointerEvent)=>pointer.current.set((event.clientX/window.innerWidth-.5)*2,-(event.clientY/window.innerHeight-.5)*2);window.addEventListener('pointermove',move,{passive:true});return()=>{media.removeEventListener('change',update);window.removeEventListener('pointermove',move);canvas.current?.removeEventListener('webglcontextlost',lost.current);};},[]);
  const palette=palettes[state];
  return <div className="core-stage" aria-label={`Holographic AI core, ${state.toLowerCase()} state`} style={{'--core-accent':palette.primary} as CSSProperties}>
    {fallback?<div className="webgl-fallback"><span>◈</span><b>HOLOGRAPHIC CORE</b><small>WebGL unavailable · HUD fallback active</small></div>:<Canvas dpr={[1,1.5]} camera={{position:[0,1.4,5.2],fov:42}} gl={{antialias:true,powerPreference:'high-performance'}} onCreated={({gl})=>{canvas.current=gl.domElement;gl.domElement.addEventListener('webglcontextlost',lost.current);}}><Scene state={state} reducedMotion={reducedMotion} pointer={pointer} onFps={setFps}/></Canvas>}
    <div className="core-reticle"><i/><i/><i/><span>AI CORE // {state}</span><small>GPU // {fps} FPS · TACTICAL HUD</small></div>
  </div>;
}
