Phân tích kỹ các điểm sau dựa trên vùng ảnh hưởng (Blast Radius) đính kèm:
1. Breaking change / lệch contract ở caller hiện hữu.
2. Lỗi null/exception, race condition, transaction/DB lock, bảo mật.
3. Đề xuất bộ test cần chạy lại.

Dùng khối BLAST_RADIUS trong artifact; không bỏ qua caller depth-2 khi chữ ký API đổi.
