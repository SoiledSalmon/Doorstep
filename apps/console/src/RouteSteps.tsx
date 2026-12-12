import { useEffect, useRef } from 'react';
import type { components } from '@doorstep/shared/api-types';

type Route = components['schemas']['Route'];

export function RouteSteps({ route }: { route: Route }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const view = canvas.current;
    const context = view?.getContext('2d');
    const points = route.geometry.coordinates;
    if (!view || !context || !points.length) return;
    const lon = points.map(point => point[0]);
    const lat = points.map(point => point[1]);
    const west = Math.min(...lon);
    const south = Math.min(...lat);
    const longitudeScale = Math.cos(south * Math.PI / 180);
    const padding = 22;
    const scale = Math.min(
      (view.width - 2 * padding) / Math.max((Math.max(...lon) - west) * longitudeScale, 1e-9),
      (view.height - 2 * padding) / Math.max(Math.max(...lat) - south, 1e-9),
    );
    const xy = (point: number[]) => [
      padding + (point[0] - west) * longitudeScale * scale,
      view.height - padding - (point[1] - south) * scale,
    ];
    context.clearRect(0, 0, view.width, view.height);
    context.beginPath();
    points.map(xy).forEach(([x, y], index) => index ? context.lineTo(x, y) : context.moveTo(x, y));
    context.strokeStyle = '#1d654e';
    context.lineWidth = 5;
    context.lineCap = 'round';
    context.stroke();
    for (const [point, color] of [[points[0], '#1d654e'], [points.at(-1)!, '#9c3e1e']] as const) {
      const [x, y] = xy(point);
      context.beginPath();
      context.arc(x, y, 7, 0, Math.PI * 2);
      context.fillStyle = color;
      context.fill();
    }
  }, [route]);

  return <>
    <p>{Math.round(route.distanceM)} m · Graph {route.graphVersionNumber ?? route.graphVersionId}</p>
    {route.approximate && <p>Approximate destination. An entrance has yet to be mapped.</p>}
    <canvas ref={canvas} width={480} height={220} className="route-preview"
      role="img" aria-label="Recorded walking path with the start in green and the destination in orange" />
    <ol>{route.steps.map((step, index) => <li key={index}>{step.instruction}</li>)}</ol>
  </>;
}
