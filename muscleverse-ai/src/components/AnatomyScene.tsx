import { Canvas, useFrame } from '@react-three/fiber';
import type { ThreeEvent } from '@react-three/fiber';
import { Html, OrbitControls, PerspectiveCamera } from '@react-three/drei';
import { useEffect, useRef, useState } from 'react';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import type { Group, Material, Mesh, Object3D } from 'three';
import type { Exercise } from '../data';

type FigureProps = { selected: string; onSelect: (name: string) => void; pose?: number; targets?: string[] };
const colors: Record<string,string> = { Chest:'#e55c7b', Abs:'#eea35a', Obliques:'#d77b59', Shoulders:'#e8c15c', Biceps:'#c77cf0', Triceps:'#886de0', Forearms:'#d89a72', Glutes:'#db6685', Quads:'#4dc6b0', Hamstrings:'#4299d0', Calves:'#5478d8', Spine:'#d7d9e8', Support:'#777b98' };
function Muscle({name, position, scale, selected, onSelect}:{name:string;position:[number,number,number];scale:[number,number,number];selected:boolean;onSelect:(x:string)=>void}) {
 return <mesh name={name} position={position} scale={scale} onClick={(e)=>{e.stopPropagation();onSelect(name)}} data-muscle={name}>
  <capsuleGeometry args={[0.22,0.65,8,16]} /><meshStandardMaterial color={selected?'#64f5dd':colors[name]||'#9b8cff'} emissive={selected?'#1c857c':'#000000'} emissiveIntensity={selected?0.7:0.1} roughness={0.42}/>
 </mesh>;
}
function Figure({selected,onSelect,pose=0,targets=[]}:FigureProps) {
 const leftArm=useRef<Group>(null); const rightArm=useRef<Group>(null); const leftLeg=useRef<Group>(null); const rightLeg=useRef<Group>(null);
 useFrame((state)=>{ const t=state.clock.getElapsedTime(); const wave=pose*Math.sin(t*3); if(leftArm.current) leftArm.current.rotation.z=-0.12-wave*0.25; if(rightArm.current) rightArm.current.rotation.z=0.12+wave*0.25; if(leftLeg.current) leftLeg.current.rotation.x=pose*Math.sin(t*2)*0.18; if(rightLeg.current) rightLeg.current.rotation.x=-pose*Math.sin(t*2)*0.18; });
 const pick=(n:string)=>onSelect(n); const active=(n:string)=>selected===n||targets.includes(n);
 return <group name="articulated-human" position={[0,-1.15,0]}>
  <group name="spine-neck-head"><mesh position={[0,1.25,0]} scale={[.42,.68,.25]}><sphereGeometry args={[1,20,14]}/><meshStandardMaterial color={colors.Spine}/></mesh><mesh name="Neck" position={[0,2.02,0]} scale={[.18,.28,.18]}><cylinderGeometry args={[1,1,1,12]}/><meshStandardMaterial color={colors.Support}/></mesh><mesh name="Head" position={[0,2.47,0]} scale={[.3,.35,.3]}><sphereGeometry args={[1,20,14]}/><meshStandardMaterial color="#e5b08b"/></mesh></group>
  <Muscle name="Chest" position={[0,.8,.28]} scale={[1.55,.52,.48]} selected={active('Chest')} onSelect={pick}/><Muscle name="Abs" position={[0,.05,.3]} scale={[.7,.82,.4]} selected={active('Abs')} onSelect={pick}/><Muscle name="Obliques" position={[-.66,.02,.25]} scale={[.3,.7,.32]} selected={active('Obliques')} onSelect={pick}/><Muscle name="Obliques" position={[.66,.02,.25]} scale={[.3,.7,.32]} selected={active('Obliques')} onSelect={pick}/>
  <group name="left-shoulder-joint" position={[-.92,.73,0]}><Muscle name="Shoulders" position={[0,0,0]} scale={[.42,.42,.42]} selected={active('Shoulders')} onSelect={pick}/><group ref={leftArm} name="left-elbow-joint" position={[-.42,-.18,0]}><Muscle name="Biceps" position={[0,-.4,.08]} scale={[.32,.62,.3]} selected={active('Biceps')} onSelect={pick}/><Muscle name="Triceps" position={[0,-.4,-.13]} scale={[.29,.58,.25]} selected={active('Triceps')} onSelect={pick}/><group name="left-wrist-joint" position={[0,-.85,0]}><Muscle name="Forearms" position={[0,-.22,.03]} scale={[.25,.5,.22]} selected={active('Forearms')} onSelect={pick}/></group></group></group>
  <group name="right-shoulder-joint" position={[.92,.73,0]}><Muscle name="Shoulders" position={[0,0,0]} scale={[.42,.42,.42]} selected={active('Shoulders')} onSelect={pick}/><group ref={rightArm} name="right-elbow-joint" position={[.42,-.18,0]}><Muscle name="Biceps" position={[0,-.4,.08]} scale={[.32,.62,.3]} selected={active('Biceps')} onSelect={pick}/><Muscle name="Triceps" position={[0,-.4,-.13]} scale={[.29,.58,.25]} selected={active('Triceps')} onSelect={pick}/><group name="right-wrist-joint" position={[0,-.85,0]}><Muscle name="Forearms" position={[0,-.22,.03]} scale={[.25,.5,.22]} selected={active('Forearms')} onSelect={pick}/></group></group></group>
  <group ref={leftLeg} name="left-hip-knee-ankle" position={[-.47,-.58,0]}><Muscle name="Glutes" position={[0,.05,-.12]} scale={[.48,.5,.42]} selected={active('Glutes')} onSelect={pick}/><Muscle name="Quads" position={[0,-.62,.12]} scale={[.4,.82,.4]} selected={active('Quads')} onSelect={pick}/><Muscle name="Hamstrings" position={[0,-.62,-.16]} scale={[.36,.75,.35]} selected={active('Hamstrings')} onSelect={pick}/><group name="left-knee-joint" position={[0,-1.25,0]}><Muscle name="Calves" position={[0,-.43,.04]} scale={[.32,.62,.3]} selected={active('Calves')} onSelect={pick}/></group></group>
  <group ref={rightLeg} name="right-hip-knee-ankle" position={[.47,-.58,0]}><Muscle name="Glutes" position={[0,.05,-.12]} scale={[.48,.5,.42]} selected={active('Glutes')} onSelect={pick}/><Muscle name="Quads" position={[0,-.62,.12]} scale={[.4,.82,.4]} selected={active('Quads')} onSelect={pick}/><Muscle name="Hamstrings" position={[0,-.62,-.16]} scale={[.36,.75,.35]} selected={active('Hamstrings')} onSelect={pick}/><group name="right-knee-joint" position={[0,-1.25,0]}><Muscle name="Calves" position={[0,-.43,.04]} scale={[.32,.62,.3]} selected={active('Calves')} onSelect={pick}/></group></group>
 </group>;
}
const ANATOMY_ASSET_URL = '/models/anatomy/human-anatomy.glb';

type LoadedModelProps = { selected: string; onSelect: (name: string) => void; view: string };
function LoadedModel({ selected, onSelect, view }: LoadedModelProps) {
  const [scene, setScene] = useState<Object3D | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  useEffect(() => {
    let active = true;
    setStatus('loading');
    new GLTFLoader().load(ANATOMY_ASSET_URL, gltf => {
      if (!active) return;
      setScene(gltf.scene);
      setStatus('ready');
    }, undefined, () => { if (active) setStatus('error'); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    if (!scene) return;
    scene.traverse(node => {
      const mesh = node as Mesh;
      if (!mesh.isMesh) return;
      const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      materials.forEach(material => {
        const m = material as Material & { emissive?: { set: (color: string) => void }; emissiveIntensity?: number };
        if (m.emissive) { m.emissive.set(node.name === selected ? '#64f5dd' : '#000000'); m.emissiveIntensity = node.name === selected ? 0.8 : 0; }
      });
    });
  }, [scene, selected]);
  if (status === 'error') return <HtmlModelState title="Authentic anatomy asset unavailable" detail="No verified GLB is bundled. The explorer will not substitute procedural geometry." />;
  if (!scene) return <HtmlModelState title="Loading verified anatomy asset…" detail="Loading the locally bundled GLB with GLTFLoader." />;
  return <primitive object={scene} rotation-y={view === 'Back' ? Math.PI : view === 'Side' ? Math.PI / 2 : 0} onClick={(event: ThreeEvent<MouseEvent>) => { event.stopPropagation(); onSelect(event.object.name || 'Unnamed structure'); }} />;
}
function HtmlModelState({ title, detail }: { title: string; detail: string }) {
  return <Html center><div className="model-state" role="status"><strong>{title}</strong><span>{detail}</span><small>Provenance: Z-Anatomy lead under review · no asset claimed</small></div></Html>;
}
export function AnatomyScene({selected,onSelect,pose=0,targets=[],view='Front'}:{selected:string;onSelect:(name:string)=>void;pose?:number;targets?:string[];view?:string}) {
 return <div className="scene-shell" data-testid="muscle-scene" data-view={view} role="img" aria-label="Interactive 3D anatomy asset viewer"><Canvas gl={{ antialias:true }} fallback={<div className="webgl-fallback" role="alert">WebGL is unavailable. Enable hardware acceleration to view the anatomy asset.</div>}><PerspectiveCamera makeDefault position={view==='Side'?[8,1,0]:view==='Back'?[0,1,-8]:[0,1,8]}/><ambientLight intensity={1.1}/><directionalLight position={[4,6,5]} intensity={2}/><pointLight position={[-4,2,3]} color="#856cff" intensity={8}/><LoadedModel selected={selected} onSelect={onSelect} view={view}/><gridHelper args={[8,16,'#29253e','#171526']} position={[0,-2.5,0]}/><OrbitControls makeDefault enableDamping minDistance={4} maxDistance={13}/></Canvas></div>;
}
export type AnimatedSceneProps={exercise:Exercise;playing:boolean;progress:number;speed:number;onMuscle:(name:string)=>void};
export function AnimatedScene({exercise,playing,progress,speed,onMuscle}:AnimatedSceneProps){ return <AnimationCanvas exercise={exercise} playing={playing} progress={progress} speed={speed} onMuscle={onMuscle}/>; }
function AnimationCanvas(p:AnimatedSceneProps){ const phase=Math.round(p.progress*3); const pose=p.playing?Math.sin(p.progress*Math.PI*2*p.speed):0; const targets=p.exercise.primary==='Chest'?['Chest','Triceps','Shoulders']:p.exercise.primary==='Biceps'?['Biceps','Forearms']:p.exercise.primary==='Quads'?['Quads','Glutes']:p.exercise.primary==='Hamstrings'?['Hamstrings','Glutes','Back']:p.exercise.primary==='Back'?['Back','Biceps']:['Shoulders','Triceps']; return <div className="scene-shell" data-testid="exercise-scene" data-joint-pose={pose.toFixed(3)} data-phase={phase} aria-label={`${p.exercise.name} articulated animation, phase ${phase+1}`}><Canvas fallback={<div className="webgl-fallback" role="alert">WebGL is unavailable. Enable hardware acceleration to view the exercise animation.</div>}><PerspectiveCamera makeDefault position={[0,1,8]}/><ambientLight intensity={1.2}/><directionalLight position={[4,6,5]} intensity={2}/><Figure selected="" onSelect={p.onMuscle} pose={pose} targets={targets}/><OrbitControls makeDefault enableDamping minDistance={4} maxDistance={13}/></Canvas></div>; }
