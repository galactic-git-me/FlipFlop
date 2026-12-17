/** A model counts as present when its .glb file exists, whatever its review status. */
export type ModelAssetLike = {
  glb_ref?: string | null;
  status?: string;
  /** Set by the API after checking the file; undefined from older responses is treated as present. */
  model_file_available?: boolean;
} | null | undefined;

export function hasModelFile(asset: ModelAssetLike): boolean {
  return Boolean(asset?.glb_ref) && asset?.model_file_available !== false && asset?.status !== "rejected";
}
