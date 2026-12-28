from setuptools import setup, find_packages

with open("requirements.txt") as f:
    install_requires = f.read().strip().split("\n")

setup(
    name="retail_consignor_management",
    version="0.0.1",
    description="Retail Consignor Management System for ERPNext",
    author="Nardo",
    author_email="leo@nardo.ca",
    packages=find_packages(),
    zip_safe=False,
    include_package_data=True,
    install_requires=install_requires
)
