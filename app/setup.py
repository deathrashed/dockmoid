from pathlib import Path
from shutil import copy2, copytree

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist


def stage_artwork(destination):
    source = Path(__file__).resolve().parent / "dockmoid_app"
    if not (source / "contents/assets").is_dir():
        source = source.parents[1]
    package = Path(destination) / "dockmoid_app"
    assets = Path("contents/assets")
    for folder in ("library", "lucide"):
        copytree(
            source / assets / folder, package / assets / folder, dirs_exist_ok=True
        )
    (package / "contents/icons").mkdir(exist_ok=True)
    for file in (
        Path("contents/icons/dockmoid.png"),
        Path("LICENSE"),
        Path("THIRD_PARTY_NOTICES.md"),
    ):
        copy2(source / file, package / file)


class BuildPy(build_py):
    def run(self):
        super().run()
        if not getattr(self, "editable_mode", False):
            stage_artwork(self.build_lib)


class Sdist(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        stage_artwork(base_dir)


setup(cmdclass={"build_py": BuildPy, "sdist": Sdist})
