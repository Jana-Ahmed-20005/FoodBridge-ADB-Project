"""M2 benchmarks.
- insert throughput: B+ vs LSM
- point lookup: B+ vs LSM (with/without bloom)
- range scan: B+ vs LSM
- index vs full scan at selectivity 0.1%, 1%, 10%, 50%
- read-heavy (90/10) vs write-heavy (10/90)
- index size and build time
"""


def main():
    raise NotImplementedError


if __name__ == "__main__":
    main()
