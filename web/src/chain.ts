// Reads Base Sepolia from the browser: identity, feedback events, and payment receipts.
import { createPublicClient, http, type Hex, type AbiEvent } from "viem";
import { baseSepolia } from "viem/chains";
import abis from "./abis.json";
import { usdcPaid, type FeedbackRow, type Payment } from "./verify";

export const RPC_URL = "https://base-sepolia-rpc.publicnode.com";
export const EXPLORER = "https://sepolia.basescan.org";
export const IDENTITY = "0x8004A818BFB912233c491871b3d84c89A494BD9e";
export const REPUTATION = "0x8004B663056A597Dffe9eCcC1965A193B7388713";
export const VALIDATION = "0x19521306928A9C3c9213bfA3C5c2937a6176d4e5";
export const USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e";
/** Most blocks one lookup may scan (~2.3 days on Base), so a visitor cannot run up huge scans. */
export const MAX_SCAN_BLOCKS = 100_000n;

export const client = createPublicClient({ chain: baseSepolia, transport: http(RPC_URL) });

const event = (name: string) =>
  (abis.reputation as unknown as AbiEvent[]).find((e) => e.name === name)!;

export interface AgentIdentity {
  owner: string;
  wallet: string;
  uri: string;
}

export async function identity(agentId: bigint): Promise<AgentIdentity> {
  const call = (functionName: "ownerOf" | "getAgentWallet" | "tokenURI") =>
    client.readContract({ address: IDENTITY, abi: abis.identity, functionName, args: [agentId] });
  const [owner, wallet, uri] = await Promise.all([
    call("ownerOf"),
    call("getAgentWallet"),
    call("tokenURI"),
  ]);
  return { owner: String(owner).toLowerCase(), wallet: String(wallet).toLowerCase(), uri: String(uri) };
}

/** Logs in windows that halve when the RPC refuses, like ChainRegistry._logs. */
async function logs(name: string, agentId: bigint, from: bigint, to: bigint, onProgress?: (b: bigint) => void) {
  const out = [];
  let chunk = 50_000n;
  let start = from;
  while (start <= to) {
    const end = start + chunk - 1n > to ? to : start + chunk - 1n;
    try {
      out.push(
        ...(await client.getLogs({
          address: REPUTATION,
          event: event(name),
          args: { agentId },
          fromBlock: start,
          toBlock: end,
        })),
      );
    } catch (e) {
      if (chunk <= 1_000n) throw e;
      chunk /= 2n;
      continue;
    }
    onProgress?.(end);
    start = end + 1n;
  }
  return out;
}

export async function feedback(
  agentId: bigint,
  from: bigint,
  to: bigint,
  onProgress?: (b: bigint) => void,
): Promise<FeedbackRow[]> {
  const created = await logs("NewFeedback", agentId, from, to, onProgress);
  const revoked = await logs("FeedbackRevoked", agentId, from, to);
  const gone = new Set(
    revoked.map((e) => {
      const a = e.args as { clientAddress: string; feedbackIndex: bigint };
      return `${a.clientAddress.toLowerCase()}:${a.feedbackIndex}`;
    }),
  );
  return created.map((e) => {
    const a = e.args as {
      agentId: bigint; clientAddress: string; feedbackIndex: bigint; value: bigint;
      valueDecimals: number; tag1: string; feedbackURI: string; feedbackHash: Hex;
    };
    const client = a.clientAddress.toLowerCase();
    return {
      agentId: a.agentId, client, index: a.feedbackIndex, value: a.value,
      decimals: Number(a.valueDecimals), tag1: a.tag1, feedbackURI: a.feedbackURI,
      feedbackHash: a.feedbackHash, block: e.blockNumber ?? 0n, tx: e.transactionHash ?? "0x",
      revoked: gone.has(`${client}:${a.feedbackIndex}`),
    };
  });
}

export async function paymentLookup(tx: Hex, payer: string, payee: string): Promise<Payment | null> {
  try {
    const receipt = await client.getTransactionReceipt({ hash: tx });
    if (receipt.status !== "success") return null;
    const usd = usdcPaid(receipt.logs, USDC, payer, payee);
    return usd > 0 ? { txHash: tx.toLowerCase(), usd } : null;
  } catch {
    return null;
  }
}
