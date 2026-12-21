export interface SourceFileSelection {
  files: File[];
  rejected: number;
  rejected_names: string[];
}

export function selectSourceFiles(
  files: Iterable<File>,
  existingCount = 0,
): SourceFileSelection {
  const available = Math.max(0, 10 - existingCount);
  const selected = Array.from(files).slice(0, available);
  const all = Array.from(files);
  return {
    files: selected,
    rejected: Math.max(0, all.length - selected.length),
    rejected_names: all.slice(available).map((file) => file.name),
  };
}
