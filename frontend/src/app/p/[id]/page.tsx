"use client";

/** Post detail with the comments thread. */

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

import { PostCard, RichText, type EntityOut, type PostOut } from "@/components/feed/PostCard";
import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, Button, EmptyState, Field, Spinner } from "@/components/ui/primitives";
import { useInfiniteSentinel, useT } from "@/hooks";
import { api, cursorPaginated } from "@/lib/api";

interface CommentOut {
  id: string;
  author: { id: string; username: string; display_name: string; avatar_url: string | null };
  body: string;
  entities: EntityOut[];
  like_count: number;
  reply_count: number;
  viewer_liked: boolean;
  replies: CommentOut[];
  created_at: string;
}

export default function PostDetailPage() {
  const params = useParams<{ id: string }>();
  const postId = params.id;
  const { t } = useT();
  const queryClient = useQueryClient();
  const [body, setBody] = useState("");

  const post = useQuery({
    queryKey: ["post", postId],
    queryFn: () => api.get<PostOut>(`/posts/${postId}`),
  });

  const comments = useInfiniteQuery({
    queryKey: ["comments", postId],
    ...cursorPaginated<CommentOut>(`/posts/${postId}/comments`, { limit: 20 }),
  });

  const addComment = useMutation({
    mutationFn: (text: string) => api.post(`/posts/${postId}/comments`, { body: text }),
    onSuccess: () => {
      setBody("");
      void queryClient.invalidateQueries({ queryKey: ["comments", postId] });
      void queryClient.invalidateQueries({ queryKey: ["post", postId] });
    },
  });

  const items = comments.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void comments.fetchNextPage(),
    Boolean(comments.hasNextPage) && !comments.isFetchingNextPage,
  );

  return (
    <>
      <NavigationBar title={t("post.comment")} back={{ href: "/", label: t("nav.back") }} />

      {post.isLoading ? (
        <div className="grid place-items-center py-12"><Spinner /></div>
      ) : post.data ? (
        <PostCard post={post.data} />
      ) : (
        <EmptyState title={t("state.notFound")} hint={t("state.notFoundHint")} />
      )}

      <section aria-label={t("post.comment")} className="px-4">
        {items.length === 0 && !comments.isLoading ? (
          <p className="py-6 text-center text-subhead text-label-secondary">{t("chat.empty")}</p>
        ) : (
          <ul className="flex flex-col gap-4 py-2">
            {items.map((comment) => (
              <li key={comment.id}>
                <CommentRow comment={comment} />
                {comment.replies.length > 0 && (
                  <ul className="mt-3 flex flex-col gap-3 ps-11">
                    {comment.replies.map((reply) => (
                      <li key={reply.id}><CommentRow comment={reply} compact /></li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        )}

        <div ref={sentinelRef} className="grid place-items-center py-4" aria-hidden="true">
          {comments.isFetchingNextPage && <Spinner size={18} />}
        </div>
      </section>

      {post.data?.comments_enabled !== false && (
        <form
          className="material-thin sticky bottom-0 flex items-end gap-2 px-4 py-3 pb-safe-bottom"
          onSubmit={(event) => {
            event.preventDefault();
            if (body.trim()) addComment.mutate(body.trim());
          }}
        >
          <div className="flex-1">
            <Field
              label={t("post.addComment")}
              value={body}
              onChange={(event) => setBody(event.target.value)}
              placeholder={t("post.addComment")}
            />
          </div>
          <Button type="submit" variant="plain" loading={addComment.isPending} disabled={!body.trim()}>
            {t("post.postComment")}
          </Button>
        </form>
      )}
    </>
  );
}

function CommentRow({ comment, compact: isCompact }: { comment: CommentOut; compact?: boolean }) {
  const { t, relative } = useT();
  return (
    <div className="flex gap-3">
      <Avatar src={comment.author.avatar_url} name={comment.author.display_name} size={isCompact ? 28 : 34} />
      <div className="min-w-0 flex-1">
        <p className="bidi-isolate text-subhead">
          <span className="me-1.5 font-semibold">{comment.author.username}</span>
          <RichText text={comment.body} entities={comment.entities} />
        </p>
        <div className="flex items-center gap-3 pt-0.5 text-caption text-label-secondary">
          <time dateTime={comment.created_at}>{relative(comment.created_at)}</time>
          {comment.like_count > 0 && <span>{t("post.likes", { count: comment.like_count })}</span>}
          <button type="button" className="font-medium">{t("chat.reply")}</button>
        </div>
      </div>
      <button type="button" aria-label={t("post.like")} aria-pressed={comment.viewer_liked} className="pressable grid h-8 w-8 place-items-center">
        <svg width="15" height="15" viewBox="0 0 24 24" fill={comment.viewer_liked ? "var(--red)" : "none"} stroke={comment.viewer_liked ? "var(--red)" : "currentColor"} strokeWidth="2" aria-hidden="true">
          <path d="M12 20.4s-7.6-4.6-7.6-9.6A4.4 4.4 0 0 1 12 8a4.4 4.4 0 0 1 7.6 2.8c0 5-7.6 9.6-7.6 9.6z" strokeLinecap="round" />
        </svg>
      </button>
    </div>
  );
}
