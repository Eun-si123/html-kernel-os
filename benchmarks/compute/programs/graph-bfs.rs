// Independent Rust equivalent of examples/algorithms/graph-bfs.html.
fn main() {
    let edges: [u64; 8] = [6, 8, 24, 32, 32, 64, 0, 0];
    let start = 0usize;
    let mut dist = [8u64; 8];
    let mut queue = [0u64; 8];
    let mut head = 0usize;
    let mut tail = 1usize;
    queue[0] = start as u64;
    dist[start] = 0;
    while head < tail {
        let u = queue[head] as usize;
        head += 1;
        for v in 0..8usize {
            if ((edges[u] >> v) & 1) != 0 && dist[v] == 8 {
                dist[v] = dist[u] + 1;
                queue[tail] = v as u64;
                tail += 1;
            }
        }
    }
    println!("{tail}");
    for d in dist {
        println!("{d}");
    }
    for i in 0..tail {
        println!("{}", queue[i]);
    }
}
