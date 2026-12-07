from setuptools import find_packages, setup

setup(
    name="linuxdisk",
    version="1.1.0",
    description="CrystalDisk Unified Suite for Ubuntu and Linux Desktop",
    author="Alex Uribarri",
    package_dir={"": "src"},
    packages=find_packages(where="src"),
    entry_points={
        "console_scripts": [
            "linuxdisk = linuxdisk.app:main",
        ],
    },
    install_requires=[],
    python_requires=">=3.8",
)
