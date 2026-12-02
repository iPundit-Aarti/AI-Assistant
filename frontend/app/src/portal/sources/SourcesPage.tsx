import {
  Button,
  EmptyState,
  PageHeader,
  Skeleton,
  StatusChip,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@lumen/shared";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { connectorTypesQuery, principalLabel, sourcesQuery } from "../queries";

/** Every source with what its documents are doing (DESIGN §17.3 Sources). */
export function SourcesPage() {
  const sources = useQuery(sourcesQuery);
  const types = useQuery(connectorTypesQuery);
  const typeName = (type: string) =>
    types.data?.find((t) => t.type === type)?.display_name ?? type;

  const addButton = (
    <Button asChild>
      <Link to="/portal/sources/new">Add source</Link>
    </Button>
  );

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title="Sources"
        description="Where documents come from, and who may read them."
        actions={addButton}
      />
      {sources.isPending ? (
        <Skeleton className="h-32" />
      ) : (sources.data ?? []).length === 0 ? (
        <EmptyState
          title="No sources yet"
          description="Add an upload source to put files into Lumen, or connect a system it should read."
          action={addButton}
        />
      ) : (
        <Table aria-label="Sources">
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Type</TableHead>
              <TableHead>Who can see it</TableHead>
              <TableHead>Documents</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(sources.data ?? []).map((source) => {
              const counts = source.document_counts;
              const waiting = (counts.queued ?? 0) + (counts.processing ?? 0);
              return (
                <TableRow key={source.id}>
                  <TableCell>
                    <Link
                      to="/portal/sources/$sourceId"
                      params={{ sourceId: source.id }}
                      className="font-medium text-accent-text underline-offset-2 hover:underline"
                    >
                      {source.name}
                    </Link>
                  </TableCell>
                  <TableCell>{typeName(source.type)}</TableCell>
                  <TableCell>
                    {source.default_access.map(principalLabel).join(", ") ||
                      "Nobody"}
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1.5">
                      <StatusChip tone="success">
                        {counts.indexed ?? 0} indexed
                      </StatusChip>
                      {waiting > 0 && (
                        <StatusChip tone="working">
                          {waiting} waiting
                        </StatusChip>
                      )}
                      {(counts.held ?? 0) > 0 && (
                        <StatusChip tone="warning">
                          {counts.held} held
                        </StatusChip>
                      )}
                      {(counts.failed ?? 0) > 0 && (
                        <StatusChip tone="danger">
                          {counts.failed} failed
                        </StatusChip>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
