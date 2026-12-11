    async def acquire_lock(
        self,
        name: str,
        owner: str,
        minutes: int = 5,
    ) -> bool:
        from pymongo import ReturnDocument
        from pymongo.errors import DuplicateKeyError

        now = utcnow()
        lock_id = f"lock:{name}"

        try:
            document = await self.meta.find_one_and_update(
                {
                    "_id": lock_id,
                    "$or": [
                        {"expires_at": {"$lt": now}},
                        {"owner": owner},
                    ],
                },
                {
                    "$set": {
                        "owner": owner,
                        "expires_at": now + timedelta(minutes=minutes),
                    }
                },
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            return False

        return bool(
            document
            and document.get("owner") == owner
        )

    async def release_lock(
        self,
        name: str,
        owner: str,
    ) -> None:
        await self.meta.delete_one(
            {
                "_id": f"lock:{name}",
                "owner": owner,
            }
        )