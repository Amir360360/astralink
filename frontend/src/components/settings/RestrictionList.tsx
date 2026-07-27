"use client";

/**
 * Blocked and muted accounts.
 *
 * One component, two routes. The lists are identical in shape and differ only in the
 * endpoint and the verb, and blocking versus muting is exactly the kind of distinction
 * that a shared component keeps honest: unblocking and unmuting are different calls with
 * different consequences, so they are passed in rather than inferred.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { AsyncBoundary, Group, PersonRow, SettingsScreen } from "@/components/settings/Shell";
import { Avatar, Button, EmptyState } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";

export interface RestrictedUser {
  user: {
    id: string;
    username: string;
    display_name: string;
    avatar_url: string | null;
  };
  created_at: string;
}

export function RestrictionList({
  title,
  listPath,
  removePath,
  removeLabel,
  emptyTitle,
  emptyHint,
  footnote,
  queryKey,
}: {
  title: string;
  listPath: string;
  removePath: (userId: string) => string;
  removeLabel: string;
  emptyTitle: string;
  emptyHint: string;
  footnote: string;
  queryKey: string;
}) {
  const { t, relative } = useT();
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: [queryKey],
    queryFn: () => api.get<RestrictedUser[]>(listPath),
  });

  const remove = useMutation({
    mutationFn: (userId: string) => api.delete(removePath(userId)),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: [queryKey] }),
  });

  const rows = query.data ?? [];

  return (
    <SettingsScreen title={title} backLabel={t("settings.title")}>
      <AsyncBoundary
        isLoading={query.isLoading}
        error={query.error}
        isEmpty={rows.length === 0}
        emptyState={<EmptyState title={emptyTitle} hint={emptyHint} />}
      >
        <Group footnote={footnote}>
          {rows.map((row) => (
            <PersonRow
              key={row.user.id}
              href={`/${row.user.username}`}
              avatar={
                <Avatar src={row.user.avatar_url} name={row.user.display_name} size={40} />
              }
              primary={row.user.display_name}
              secondary={`@${row.user.username} · ${relative(row.created_at)}`}
              action={
                <Button
                  size="sm"
                  variant="tinted"
                  loading={remove.isPending && remove.variables === row.user.id}
                  onClick={() => remove.mutate(row.user.id)}
                >
                  {removeLabel}
                </Button>
              }
            />
          ))}
        </Group>
      </AsyncBoundary>
    </SettingsScreen>
  );
}
