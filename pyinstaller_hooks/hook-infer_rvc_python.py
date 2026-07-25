# RVC and Fairseq contain source-sensitive imports:
#
# - RVC decorates helper functions with @torch.jit.script, which asks inspect
#   for their original .py source.
# - Fairseq registry packages enumerate their package directories with
#   os.listdir() before dynamically importing modules.
#
# PyInstaller's default PYZ mode provides bytecode through a frozen importer,
# but it does not create those package directories on disk. Collect both
# packages as source so TorchScript and Fairseq's registries can access the
# real filesystem layout in the frozen application.
module_collection_mode = {
    "infer_rvc_python": "py",
    "fairseq": "py",
}
