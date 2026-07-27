"use client";

/**
 * Progressive image reveal: skeleton → blurhash → sharp, cross-faded.
 *
 * The blurhash arrives inside the JSON payload, so a recognisable blur is painted
 * before a single image byte has been requested. That is the whole trick: the gap
 * between "layout appears" and "image appears" stops being a grey box and becomes a
 * colour-correct impression of the photo.
 *
 * Decoding happens on a canvas at 32×32 and is then scaled up by the browser — a
 * full-size decode would cost more than the image it is standing in for.
 */

import { decode } from "blurhash";
import { motion } from "framer-motion";
import { useEffect, useRef, useState } from "react";

import { crossFade, prefersReducedMotion } from "@/lib/motion";

interface SmartImageProps {
  src: string | null | undefined;
  alt: string;
  blurhash?: string | null;
  averageColor?: string | null;
  width?: number | null;
  height?: number | null;
  /** Rendition URLs for `srcset`, so the browser picks the right size. */
  srcSet?: string;
  sizes?: string;
  className?: string;
  priority?: boolean;
  onClick?: () => void;
}

export function SmartImage({
  src,
  alt,
  blurhash,
  averageColor,
  width,
  height,
  srcSet,
  sizes = "(max-width: 640px) 100vw, 640px",
  className = "",
  priority = false,
  onClick,
}: SmartImageProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [loaded, setLoaded] = useState(false);
  const reduced = prefersReducedMotion();

  // Reserve the exact aspect ratio up front so nothing shifts when the image lands.
  // Layout shift is both a Core Web Vital and the single most irritating visual bug.
  const aspectRatio = width && height ? `${width} / ${height}` : "4 / 5";

  useEffect(() => {
    if (!blurhash || !canvasRef.current) return;
    try {
      const pixels = decode(blurhash, 32, 32);
      const context = canvasRef.current.getContext("2d");
      if (!context) return;
      const imageData = context.createImageData(32, 32);
      imageData.data.set(pixels);
      context.putImageData(imageData, 0, 0);
    } catch {
      // A malformed hash is not worth failing a render over — the average colour or
      // the skeleton covers it.
    }
  }, [blurhash]);

  return (
    <div
      className={`relative overflow-hidden bg-fill-tertiary ${className}`}
      style={{ aspectRatio, backgroundColor: averageColor ?? undefined }}
      onClick={onClick}
    >
      {!blurhash && !loaded && <div className="skeleton absolute inset-0" aria-hidden="true" />}

      {blurhash && (
        <canvas
          ref={canvasRef}
          width={32}
          height={32}
          aria-hidden="true"
          className="absolute inset-0 h-full w-full"
          // The browser's own upscaling of a 32px canvas is exactly the blur we want.
          style={{ filter: "blur(2px)", transform: "scale(1.05)" }}
        />
      )}

      {src && (
        <motion.img
          src={src}
          srcSet={srcSet}
          sizes={sizes}
          alt={alt}
          loading={priority ? "eager" : "lazy"}
          decoding="async"
          fetchPriority={priority ? "high" : "auto"}
          className="absolute inset-0 h-full w-full object-cover"
          initial={{ opacity: 0 }}
          animate={{ opacity: loaded ? 1 : 0 }}
          transition={reduced ? crossFade : { duration: 0.24, ease: [0.32, 0.72, 0, 1] }}
          onLoad={() => setLoaded(true)}
          // A broken URL should leave the blurhash visible rather than showing a
          // browser's broken-image glyph.
          onError={() => setLoaded(false)}
        />
      )}
    </div>
  );
}

/** Build a `srcset` from the media renditions the API returns. */
export function buildSrcSet(
  renditions: { label: string; url: string; width?: number | null }[] | undefined,
): string | undefined {
  if (!renditions?.length) return undefined;
  const entries = renditions
    .filter((rendition) => rendition.width && !rendition.label.endsWith("p"))
    .map((rendition) => `${rendition.url} ${rendition.width}w`);
  return entries.length ? entries.join(", ") : undefined;
}
