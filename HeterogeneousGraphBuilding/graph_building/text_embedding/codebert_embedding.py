import torch
import torch.nn.functional as F

from transformers import AutoTokenizer, AutoModel

def embed_with_codebert(
    text: str,
    tokenizer: AutoTokenizer,
    model: AutoModel,
    max_length: int = 128,
) -> torch.Tensor:
    """
    Embed ONE commit message into ONE vector using CodeBERT.
    Returns a 1D tensor on CPU.
    """

    # validate input string
    if text.strip() == "" or text is None or not isinstance(text, str):
        raise ValueError("commit_msg is invalid")

    # tokenize text
    inputs = tokenizer(
        text,
        truncation=True,
        max_length=max_length,
        return_tensors="pt",
    )

    # Move tensors to model device
    input_ids = inputs["input_ids"].to(model.device)
    attention_mask = inputs["attention_mask"].to(model.device)

    # Forward pass (no gradients)
    with torch.no_grad():
        outputs = model(
            input_ids=input_ids,
            attention_mask=attention_mask,
            return_dict=True,
        )

        # Shape: (1, sequence_length, hidden_dim)
        token_embeddings = outputs.last_hidden_state

        # Mean pooling
        # Expand mask: (1, L) -> (1, L, 1)
        expanded_mask = attention_mask.unsqueeze(dim=2).float()

        # Zero-out padding tokens
        masked_embeddings = token_embeddings * expanded_mask

        # Sum token vectors
        sum_embeddings = masked_embeddings.sum(dim=1)

        # Count valid (non-padding) tokens
        token_count = expanded_mask.sum(dim=1)

        # Avoid division by zero
        token_count = torch.clamp(token_count, min=1e-9)

        # Mean pooling
        pooled_embedding = sum_embeddings / token_count

        # normalize the embedding vectors
        pooled_embedding = F.normalize(pooled_embedding, p=2, dim=1)

    # Return 1D tensor (on model's device - GPU if available)
    pooled_embedding = pooled_embedding.squeeze(dim=0)

    return pooled_embedding

