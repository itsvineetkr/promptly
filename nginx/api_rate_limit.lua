-- Serialize decisions per IP so concurrent requests cannot exceed the allowance.
local lock = require("resty.lock"):new("api_limit_locks")
local ip = ngx.var.binary_remote_addr
local elapsed, err = lock:lock(ip)
if not elapsed then
    ngx.log(ngx.ERR, "API rate limit lock failed: ", err)
    return ngx.exit(503)
end

local limits = ngx.shared.api_limits
local now = ngx.now()
local window = tonumber(ngx.var.api_window_seconds)
local block = tonumber(ngx.var.api_block_seconds)
local maximum = tonumber(ngx.var.api_request_limit)
local count_key = "count:" .. ip
local block_key = "block:" .. ip
local blocked_until = limits:get(block_key)

local function reject(until_time)
    lock:unlock()
    ngx.header["Retry-After"] = math.max(1, math.ceil(until_time - now))
    ngx.status = 429
    ngx.header.content_type = "application/json"
    ngx.say('{"detail":"Too many requests. Try again after the block expires."}')
    return ngx.exit(429)
end

if blocked_until and blocked_until > now then
    return reject(blocked_until)
end

local count = limits:get(count_key) or 0
if count >= maximum then
    -- safe_set never evicts another visitor's live block when memory is full.
    local ok, store_err = limits:safe_set(block_key, now + block, block)
    if not ok then
        lock:unlock()
        ngx.log(ngx.ERR, "API rate limit storage failed: ", store_err)
        return ngx.exit(503)
    end
    limits:delete(count_key)
    return reject(now + block)
end

-- The first request starts the window; later requests do not extend its TTL.
local ok, store_err
if count == 0 then
    ok, store_err = limits:safe_set(count_key, 1, window)
else
    ok, store_err = limits:incr(count_key, 1)
end
lock:unlock()
if not ok then
    ngx.log(ngx.ERR, "API rate limit storage failed: ", store_err)
    return ngx.exit(503)
end
