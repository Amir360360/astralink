import { SkeletonPost } from "@/components/ui/primitives";

/**
 * Route-level loading UI. Skeletons rather than a spinner: a skeleton communicates the
 * *shape* of what is coming, so the page appears to assemble rather than to stall.
 */
export default function Loading() {
  return (
    <div aria-busy="true" aria-label="Loading">
      <SkeletonPost />
      <SkeletonPost />
      <SkeletonPost />
    </div>
  );
}
