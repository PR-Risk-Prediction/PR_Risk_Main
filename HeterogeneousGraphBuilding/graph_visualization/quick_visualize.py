#!/usr/bin/env python3
"""
Quick graph visualization test for PR 16393
"""
import pickle
from pathlib import Path
import matplotlib.pyplot as plt
import networkx as nx

# Load the graph we already built
graph_path = Path(__file__).resolve().parents[2] / "graphs" / "apache_kafka" / "PR_639.pkl"
print(f"Loading graph from {graph_path}...")

with open(graph_path, 'rb') as f:
    graph_dict = pickle.load(f)

print("✓ Graph loaded\n")

# Create NetworkX graph
G = nx.DiGraph()

# Add nodes
pr_id = 'PR_0'
G.add_node(pr_id, node_type='PR', color='#FF6B6B')

# Add commits
num_commits = graph_dict['commit']['x'].shape[0]
for i in range(num_commits):
    G.add_node(f'C{i}', node_type='Commit', color='#4ECDC4')

# Add files (limit to first 50 for visualization)
num_files = min(50, graph_dict['file']['x'].shape[0])
for i in range(num_files):
    G.add_node(f'F{i}', node_type='File', color='#95E1D3')

# Add authors
num_authors = graph_dict['author']['x'].shape[0] if graph_dict['author']['x'].ndim > 1 else 1
for i in range(num_authors):
    G.add_node(f'A{i}', node_type='Author', color='#FFE66D')

# Add edges (BOTTOM-UP) with edge type tracking
print("Adding edges...")

edge_lists = {
    'File→Commit': [],
    'Commit→PR': [],
    'Author→Commit': [],
    'Author→PR': []
}

# File → Commit
file_commit = graph_dict[('file', 'modified_by', 'commit')]['edge_index']
edges_added = 0
for i in range(file_commit.shape[1]):
    src, dst = file_commit[0, i], file_commit[1, i]
    if src < num_files:  # Only add if file is in our limited set
        G.add_edge(f'F{src}', f'C{dst}', edge_type='File→Commit')
        edge_lists['File→Commit'].append((f'F{src}', f'C{dst}'))
        edges_added += 1
print(f"  File→Commit: {edges_added} edges")

# Commit → PR
commit_pr = graph_dict[('commit', 'belongs_to', 'pr')]['edge_index']
for i in range(commit_pr.shape[1]):
    src, dst = commit_pr[0, i], commit_pr[1, i]
    G.add_edge(f'C{src}', f'PR_{dst}', edge_type='Commit→PR')
    edge_lists['Commit→PR'].append((f'C{src}', f'PR_{dst}'))
print(f"  Commit→PR: {commit_pr.shape[1]} edges")

# Author → Commit
author_commit = graph_dict[('author', 'authored', 'commit')]['edge_index']
for i in range(author_commit.shape[1]):
    src, dst = author_commit[0, i], author_commit[1, i]
    G.add_edge(f'A{src}', f'C{dst}', edge_type='Author→Commit')
    edge_lists['Author→Commit'].append((f'A{src}', f'C{dst}'))
print(f"  Author→Commit: {author_commit.shape[1]} edges")

# Author → PR
author_pr = graph_dict[('author', 'created', 'pr')]['edge_index']
for i in range(author_pr.shape[1]):
    src, dst = author_pr[0, i], author_pr[1, i]
    G.add_edge(f'A{src}', f'PR_{dst}', edge_type='Author→PR')
    edge_lists['Author→PR'].append((f'A{src}', f'PR_{dst}'))
print(f"  Author→PR: {author_pr.shape[1]} edges")

print(f"\nGraph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

# Create visualization
print("\nCreating visualization...")
plt.figure(figsize=(20, 16))

# Position nodes
pos = nx.spring_layout(G, k=2, iterations=50, seed=42)

# Draw nodes by type
node_colors = {'PR': '#FF6B6B', 'Commit': '#4ECDC4', 'File': '#95E1D3', 'Author': '#FFE66D'}
node_sizes = {'PR': 3000, 'Commit': 1500, 'File': 300, 'Author': 1500}

for node_type, color in node_colors.items():
    nodes = [n for n, d in G.nodes(data=True) if d.get('node_type') == node_type]
    if nodes:
        nx.draw_networkx_nodes(G, pos, nodelist=nodes,
                              node_color=color,
                              node_size=node_sizes[node_type],
                              alpha=0.9, linewidths=2, edgecolors='black')

# Draw edges with better visibility - different colors for each type
edge_colors = {
    'File→Commit': '#3498DB',    # Blue
    'Commit→PR': '#E74C3C',      # Red  
    'Author→Commit': '#F39C12',  # Orange
    'Author→PR': '#9B59B6'       # Purple
}

edge_widths = {
    'File→Commit': 1.5,
    'Commit→PR': 3.0,
    'Author→Commit': 2.5,
    'Author→PR': 3.0
}

for edge_type, edges in edge_lists.items():
    if edges:
        nx.draw_networkx_edges(G, pos, edgelist=edges,
                              alpha=0.8,
                              edge_color=edge_colors[edge_type],
                              arrows=True,
                              arrowsize=15,
                              arrowstyle='->',
                              width=edge_widths[edge_type],
                              connectionstyle='arc3,rad=0.1',
                              label=edge_type)

# Draw labels for important nodes
important_nodes = {n: n for n, d in G.nodes(data=True) 
                   if d.get('node_type') in ['PR', 'Commit', 'Author']}
nx.draw_networkx_labels(G, pos, important_nodes, font_size=10,
                        font_weight='bold')

# Add legend for nodes
import matplotlib.patches as mpatches
node_legend = [
    mpatches.Patch(color='#FF6B6B', label='PR (1)'),
    mpatches.Patch(color='#4ECDC4', label=f'Commits ({num_commits})'),
    mpatches.Patch(color='#95E1D3', label=f'Files ({num_files} shown)'),
    mpatches.Patch(color='#FFE66D', label=f'Authors ({num_authors})')
]

# Add legend for edges
from matplotlib.lines import Line2D
edge_legend = [
    Line2D([0], [0], color='#3498DB', linewidth=3, label='File→Commit'),
    Line2D([0], [0], color='#E74C3C', linewidth=3, label='Commit→PR'),
    Line2D([0], [0], color='#F39C12', linewidth=3, label='Author→Commit'),
    Line2D([0], [0], color='#9B59B6', linewidth=3, label='Author→PR')
]

# Combine legends
all_legend = node_legend + edge_legend
plt.legend(handles=all_legend, loc='upper right', fontsize=11, 
           title='Nodes & Edges', title_fontsize=12)

plt.title(f'Heterogeneous Graph for PR #16393 (BOTTOM-UP)\n'
          f'Nodes: {G.number_of_nodes()}, Edges: {G.number_of_edges()}\n'
          f'File→Commit→PR, Author→Commit/PR',
          fontsize=16, fontweight='bold', pad=20)
plt.axis('off')
plt.tight_layout()

output_file = '/tmp/graph_PR_16393_visualization.png'
plt.savefig(output_file, dpi=200, bbox_inches='tight')
print(f"\n✅ Visualization saved to: {output_file}")
plt.close()

print("\n🎉 Visualization complete!")
